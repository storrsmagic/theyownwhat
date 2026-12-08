#!/usr/bin/env python3
"""
updater/process_feedback.py
===========================
Unified automated feedback assessor, fixer, and notification dispatcher for:
  1. General user feedback (`user_feedback`, submitted via FeedbackModal / POST /api/feedback)
  2. Trusted-reviewer reports (`network_error_reports`, submitted via /review)

Workflow:
  (a) Assess whether enough actionable information is provided (deterministic signals +
      Gemini structured triage with clean deterministic fallback).
  (b) If enough information is provided and verified against official public records,
      automatically apply generalized fixes (via `evaluate_reviewer_reports.py` +
      audit-gated rebuilds + cache invalidation) while maintaining strict anti-weaponization
      and source-only guarantees.
  (c) Email BOTH:
      - The submitting user (if email provided): plain-English summary of what changed
        (or why nothing was changed) + prefetch-safe HMAC buttons to confirm "Yes, fixed"
        or "No, still not fixed — explain in my own words for human review".
      - Maintainers (`salmunk@gmail.com` and `salmun@storrsmagic.org`): concise status +
        action instructions + 1-click Revert link if an automated linking rule was applied.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

import psycopg2
from psycopg2.extras import RealDictCursor

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.audit_review_routes import sign_review_token
from api.feedback import (
    ensure_review_report_followup_columns,
    ensure_user_feedback_columns,
    get_public_base_url,
    send_resolution_maintainer_email,
    send_resolution_user_email,
)
from api.gemini_models import get_cached_gemini_model
from api.linking_rules import (
    DEFAULT_RULES_JSON_PATH,
    deactivate_learned_rule,
    ensure_linking_rules_tables,
    reload_learned_rules,
    upsert_learned_rule,
)
from api.reviewer_feedback_routes import (
    ensure_reviewer_feedback_tables,
    normalize_jurisdiction,
)
from updater.evaluate_reviewer_reports import (
    evaluate_single_report,
    find_impacted_jurisdictions,
    process_pending_reports,
    rebuild_jurisdictions,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("feedback-processor")

ADVISORY_LOCK_KEY = 84729104

_PRAISE_RE = re.compile(
    r"\b(?:thank\s+you|thanks|awesome|amazing|love\s+this|great\s+(?:tool|work|site|project)|kudos)\b",
    re.IGNORECASE,
)
_SPAM_RE = re.compile(
    r"\b(?:viagra|cialis|crypto\s+signals|seo\s+backlinks|buy\s+followers|whatsapp\s+\+?\d{8,}|telegram\s+@)\b",
    re.IGNORECASE,
)
_CACHE_STALE_RE = re.compile(
    r"\b(?:stale|cache|outdated|old\s+count|wrong\s+count|doesn't\s+match|refresh|sync|update\s+date)\b",
    re.IGNORECASE,
)
_JUR_MENTION_PATTERNS: List[Tuple[re.Pattern, str]] = [
    (re.compile(r"\b(?:connecticut|hartford|new\s+haven|bridgeport|stamford|waterbury)\b", re.I), "ct"),
    (re.compile(r"\b(?:new\s+york|nyc|brooklyn|bronx|queens|manhattan|staten\s+island)\b", re.I), "ny"),
    (re.compile(r"\b(?:boston|massachusetts|worcester|springfield\s+ma|cambridge\s+ma)\b", re.I), "ma"),
    (re.compile(r"\b(?:philadelphia|philly)\b", re.I), "philadelphia"),
    (re.compile(r"\b(?:chicago|cook\s+county|illinois)\b", re.I), "il"),
    (re.compile(r"\b(?:detroit|wayne\s+county)\b", re.I), "detroit"),
    (re.compile(r"\b(?:baltimore)\b", re.I), "baltimore"),
    (re.compile(r"\b(?:minneapolis|minnesota|hennepin|st\.?\s+paul)\b", re.I), "mn"),
    (re.compile(r"\b(?:miami|florida|broward|palm\s+beach|orlando|tampa|jacksonville)\b", re.I), "fl"),
    (re.compile(r"\b(?:ohio|cleveland|columbus|cincinnati|cuyahoga|franklin\s+county|hamilton\s+county)\b", re.I), "oh"),
    (re.compile(r"\b(?:charlotte|north\s+carolina|mecklenburg|raleigh|durham)\b", re.I), "nc"),
    (re.compile(r"\b(?:virginia|norfolk|richmond\s+va|arlington\s+va|fairfax)\b", re.I), "va"),
    (re.compile(r"\b(?:washington\s*,?\s*d\.?c\.?|district\s+of\s+columbia)\b", re.I), "dc"),
    (re.compile(r"\b(?:new\s+jersey|newark|jersey\s+city|paterson)\b", re.I), "nj"),
    (re.compile(r"\b(?:california|los\s+angeles|san\s+francisco)\b", re.I), "ca"),
    (re.compile(r"\b(?:colorado|denver)\b", re.I), "co"),
    (re.compile(r"\b(?:wisconsin|milwaukee|madison)\b", re.I), "wi"),
    (re.compile(r"\b(?:vermont|burlington)\b", re.I), "vt"),
    (re.compile(r"\b(?:arkansas|little\s+rock)\b", re.I), "ar"),
    (re.compile(r"\b(?:montana|missoula|bozeman|billings)\b", re.I), "mt"),
]


def _db_url() -> str:
    raw = os.environ.get("DATABASE_URL") or "postgresql://user:password@127.0.0.1:5432/ctdata"
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


def _parse_entities(raw: Any) -> List[Dict[str, Any]]:
    if isinstance(raw, list):
        return [x for x in raw if isinstance(x, dict)]
    if isinstance(raw, str) and raw.strip():
        try:
            val = json.loads(raw)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
        except Exception:
            pass
    return []


def _infer_jurisdiction(explicit_jur: str, entities: List[Dict[str, Any]], description: str, page_url: str = "") -> str:
    if explicit_jur and explicit_jur.strip():
        return normalize_jurisdiction(explicit_jur)
    for ent in entities:
        for k in ("jurisdiction", "state"):
            if ent.get(k):
                return normalize_jurisdiction(str(ent[k]))
    for pat, jur in _JUR_MENTION_PATTERNS:
        if pat.search(description or ""):
            return jur
    # Try URL path segment like /ny, /ma, /oh, /philadelphia
    m = re.search(r"theyownwhat\.net/(?:review/)?([a-z]{2,14})(?:[/?#]|$)", str(page_url or "").lower())
    if m:
        return normalize_jurisdiction(m.group(1))
    return ""


def _deterministic_assess(row: Dict[str, Any]) -> Dict[str, Any]:
    """Fast, deterministic baseline triage (also used as fallback if Gemini is unavailable)."""
    report_type = str(row.get("report_type") or "other").strip().lower()
    desc = str(row.get("description") or "").strip()
    entities = _parse_entities(row.get("related_entities"))
    evidence_url = str(row.get("evidence_url") or "").strip()
    page_url = str(row.get("page_url") or "").strip()
    jur = _infer_jurisdiction(str(row.get("jurisdiction") or ""), entities, desc, page_url)

    if _SPAM_RE.search(desc):
        return {
            "category": "spam",
            "has_enough_info": False,
            "missing_details": [],
            "jurisdiction": jur,
            "entity_a": "",
            "entity_b": "",
            "reason_code": "other",
            "plain_english_summary": "Flagged as automated spam.",
        }

    ent_a = ""
    ent_b = ""
    if len(entities) >= 1:
        ent_a = str(entities[0].get("name") or entities[0].get("label") or entities[0].get("title") or "").strip()
    if len(entities) >= 2:
        ent_b = str(entities[1].get("name") or entities[1].get("label") or entities[1].get("title") or "").strip()

    # Pure praise / thank-you message with no bug/data complaint
    if report_type == "other" and not entities and _PRAISE_RE.search(desc) and not re.search(
        r"\b(?:bug|broken|error|wrong|incorrect|missing|fix|crash|unlink|link|merge|split)\b", desc, re.I
    ):
        return {
            "category": "praise_or_question",
            "has_enough_info": True,
            "missing_details": [],
            "jurisdiction": jur,
            "entity_a": ent_a,
            "entity_b": ent_b,
            "reason_code": "other",
            "plain_english_summary": "Thank you for the kind note! No data change was required.",
        }

    # Check completeness by report type
    missing: List[str] = []
    if report_type in ("link_request", "unlink_request"):
        if not ent_a and len(desc) < 25:
            missing.append("The exact names of the LLC(s), owner(s), or property address(es) involved")
        if report_type == "link_request" and not ent_b and len(desc) < 35:
            missing.append("Both entities/networks that should be linked together")
        if not jur:
            missing.append("The city or state where the property/entity is located")
        has_enough = len(missing) == 0 and (bool(ent_a) or len(desc) >= 25)
        return {
            "category": report_type,
            "has_enough_info": has_enough,
            "missing_details": missing,
            "jurisdiction": jur,
            "entity_a": ent_a,
            "entity_b": ent_b,
            "reason_code": "missed_shared_address" if report_type == "link_request" else "wrong_entity",
            "plain_english_summary": "Deterministic linkage assessment.",
        }

    if report_type in ("data_correction", "missing_data"):
        if not ent_a and len(desc) < 20:
            missing.append("The specific property address, LLC, or owner name affected")
        if not jur and len(desc) < 30:
            missing.append("The city or state of the property or record")
        has_enough = len(missing) == 0 and (bool(ent_a) or len(desc) >= 20)
        return {
            "category": report_type,
            "has_enough_info": has_enough,
            "missing_details": missing,
            "jurisdiction": jur,
            "entity_a": ent_a,
            "entity_b": ent_b,
            "reason_code": "stale_or_sold_property" if report_type == "data_correction" else "other",
            "plain_english_summary": "Deterministic data correction / missing data assessment.",
        }

    # Generic 'other' report
    if len(desc) < 15 and not entities and not evidence_url:
        missing.append("A brief description of the page, address, or entity where you saw the issue")
        return {
            "category": "insufficient_info",
            "has_enough_info": False,
            "missing_details": missing,
            "jurisdiction": jur,
            "entity_a": ent_a,
            "entity_b": ent_b,
            "reason_code": "other",
            "plain_english_summary": "Feedback was too brief to identify a specific change.",
        }

    return {
        "category": "bug_or_ui",
        "has_enough_info": True,
        "missing_details": [],
        "jurisdiction": jur,
        "entity_a": ent_a,
        "entity_b": ent_b,
        "reason_code": "other",
        "plain_english_summary": "General feedback or UI/feature request logged for review.",
    }


def assess_feedback_with_ai(row: Dict[str, Any]) -> Dict[str, Any]:
    """Use Gemini (fast model) to extract structured entities & assess whether enough info
    was provided, falling back cleanly to `_deterministic_assess`."""
    base = _deterministic_assess(row)
    if base["category"] == "spam":
        return base

    if str(os.environ.get("DISABLE_FEEDBACK_AI", "")).strip().lower() in ("1", "true", "yes"):
        return base

    api_key = (os.environ.get("GEMINI_KEY") or os.environ.get("GEMINI_API_KEY") or "").strip()
    if not api_key:
        return base

    try:
        import google.generativeai as genai  # type: ignore

        genai.configure(api_key=api_key)
        model_name = get_cached_gemini_model(api_key, task="fast")
        model = genai.GenerativeModel(model_name)

        entities = _parse_entities(row.get("related_entities"))
        prompt = (
            "You triage user feedback for 'They Own WHAT??', a public-records landlord ownership transparency platform "
            "covering 20 US states/cities.\n"
            "Return ONLY valid JSON (no markdown fences) with these exact keys:\n"
            "{\n"
            '  "category": "unlink_request" | "link_request" | "data_correction" | "missing_data" | "bug_or_ui" | "praise_or_question" | "insufficient_info" | "spam",\n'
            '  "has_enough_info": true | false,\n'
            '  "missing_details": ["short specific missing item", ...],\n'
            '  "jurisdiction": "2-letter state or city code like ct, ny, ma, fl, oh, nc, philadelphia, detroit, baltimore, dc, or empty string",\n'
            '  "entity_a": "primary entity/LLC/person/address mentioned or empty string",\n'
            '  "entity_b": "secondary entity/LLC/person/address to link or unlink, or empty string",\n'
            '  "reason_code": "wrong_entity" | "wrong_person" | "third_party_intermediary" | "shared_office_or_maildrop" | "same_name_different_person" | "non_landlord_entity" | "stale_or_sold_property" | "missed_shared_address" | "missed_shared_principal" | "missed_corporate_affiliate" | "other",\n'
            '  "plain_english_summary": "1-2 concise sentences summarizing the user request"\n'
            "}\n\n"
            f"Form type: {row.get('report_type')}\n"
            f"Jurisdiction hint: {row.get('jurisdiction') or base['jurisdiction'] or 'unknown'}\n"
            f"Attached entities JSON: {json.dumps(entities, default=str)[:800]}\n"
            f"Evidence URL: {row.get('evidence_url') or ''}\n"
            f"User description:\n{str(row.get('description') or '')[:1500]}\n"
        )
        resp = model.generate_content(prompt)
        raw_txt = (getattr(resp, "text", "") or "").strip()
        raw_txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_txt, flags=re.IGNORECASE | re.DOTALL).strip()
        parsed = json.loads(raw_txt)
        if not isinstance(parsed, dict):
            return base

        valid_cats = {
            "unlink_request", "link_request", "data_correction", "missing_data",
            "bug_or_ui", "praise_or_question", "insufficient_info", "spam",
        }
        cat = str(parsed.get("category") or base["category"]).strip().lower()
        if cat not in valid_cats:
            cat = base["category"]

        jur = str(parsed.get("jurisdiction") or "").strip()
        resolved_jur = normalize_jurisdiction(jur) if jur else base["jurisdiction"]

        return {
            "category": cat,
            "has_enough_info": bool(parsed.get("has_enough_info", base["has_enough_info"])),
            "missing_details": [str(x).strip() for x in (parsed.get("missing_details") or []) if str(x).strip()][:4],
            "jurisdiction": resolved_jur,
            "entity_a": str(parsed.get("entity_a") or base["entity_a"] or "").strip()[:180],
            "entity_b": str(parsed.get("entity_b") or base["entity_b"] or "").strip()[:180],
            "reason_code": str(parsed.get("reason_code") or base["reason_code"] or "other").strip(),
            "plain_english_summary": str(parsed.get("plain_english_summary") or base["plain_english_summary"]).strip()[:500],
            "ai_model": model_name,
        }
    except Exception as exc:
        logger.warning("Gemini feedback triage unavailable (%s); using deterministic triage.", exc)
        return base


def _build_revert_url(report_id: int) -> str:
    token = sign_review_token(f"review-report:{int(report_id)}", reviewer="salmunk@gmail.com", ttl_days=30)
    return f"{get_public_base_url()}/api/review-reports/revert?" + urlencode({"report_id": int(report_id), "token": token})


def _latest_source_date_for_jur(conn, jur: str) -> str:
    if not jur:
        return ""
    j_upper = jur.upper()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_name, COALESCE(external_last_updated::date::text, last_refreshed_at::date::text) AS dt
                FROM data_source_status
                WHERE UPPER(source_name) LIKE %s
                ORDER BY last_refreshed_at DESC
                LIMIT 3
                """,
                (f"{j_upper}%",),
            )
            rows = cur.fetchall()
            if rows:
                return ", ".join(f"{r[0]} ({r[1]})" for r in rows if r[1])
    except Exception:
        conn.rollback()
    return ""


def _clear_stale_kv_cache_for_jur(conn, jur: str) -> int:
    if not jur:
        return 0
    j_upper = jur.upper()
    cleared = 0
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                DELETE FROM kv_cache
                WHERE key LIKE %s
                   OR key LIKE %s
                   OR key LIKE %s
                   OR key = 'completeness_matrix'
                """,
                (f"city_stats:%{j_upper}%", f"city_top_nets:%{j_upper}%", f"monitor_non_ct:%{j_upper}%"),
            )
            cleared = cur.rowcount or 0
        conn.commit()
    except Exception:
        conn.rollback()
    return cleared


def _infer_target_type(ent: Optional[Dict[str, Any]], fallback_value: str) -> str:
    if isinstance(ent, dict):
        t = str(ent.get("type") or "").strip().lower()
        if "principal" in t or "person" in t or "owner" in t:
            return "principal"
        if "address" in t or "property" in t:
            return "property"
        if "network" in t:
            return "network"
    if re.match(r"^\d+\s+[A-Za-z]", str(fallback_value or "").strip()):
        return "address"
    return "entity"


def _process_single_user_feedback(
    conn,
    row: Dict[str, Any],
    *,
    dry_run: bool = False,
    skip_rebuild: bool = False,
    json_path: str = DEFAULT_RULES_JSON_PATH,
) -> Dict[str, Any]:
    """Assess, optionally fix, persist status, and email both user & maintainers for one `user_feedback` row."""
    fb_id = int(row["id"])
    desc = str(row.get("description") or "").strip()
    entities = _parse_entities(row.get("related_entities"))
    reviewer_email = str(row.get("reviewer_email") or "").strip()
    page_url = str(row.get("page_url") or "").strip()
    evidence_url = str(row.get("evidence_url") or "").strip()

    assessment = assess_feedback_with_ai(row)
    category = assessment["category"]
    jur = assessment.get("jurisdiction") or ""
    ent_a_obj = entities[0] if len(entities) >= 1 else None
    ent_b_obj = entities[1] if len(entities) >= 2 else None
    ent_a_val = assessment.get("entity_a") or (str(ent_a_obj.get("name") or "") if ent_a_obj else "")
    ent_b_val = assessment.get("entity_b") or (str(ent_b_obj.get("name") or "") if ent_b_obj else "")

    outcome_status = "needs_human_review"
    user_message = ""
    applied_rules: List[Dict[str, Any]] = []
    affected_jurs: List[str] = []
    linked_review_report_id: Optional[int] = None
    revert_url = ""
    maintainer_instructions: List[str] = []

    # 1. Spam -> silent ignore, zero emails
    if category == "spam":
        outcome_status = "ignored_spam"
        if not dry_run:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE user_feedback
                    SET assessment_status = 'ignored_spam',
                        assessment_summary = %s::jsonb,
                        status = 'closed',
                        assessed_at = NOW()
                    WHERE id = %s
                    """,
                    (json.dumps({"assessment": assessment}, default=str), fb_id),
                )
            conn.commit()
        return {"id": fb_id, "status": outcome_status, "emailed_user": False, "emailed_admin": False}

    # 2. Insufficient information -> ask user cleanly what is missing
    if category == "insufficient_info" or not assessment.get("has_enough_info"):
        outcome_status = "insufficient_info"
        missing_items = assessment.get("missing_details") or [
            "The specific property address, LLC/owner name, or network link",
            "The city and state where the property is located",
        ]
        assessment["missing_details"] = missing_items
        user_message = (
            "Our automated system reviewed your feedback, but didn't have enough specific details to verify "
            "and apply a change automatically. No changes were made yet. If you click 'No, still not fixed' below, "
            "you can add the missing details in your own words and a human reviewer will follow up."
        )
        maintainer_instructions = [
            "No action required right now — user was asked for the missing details automatically.",
            "You will receive an escalation email only if the user responds with more details.",
        ]

    # 3. Praise / thank-you note -> polite reply, no maintainer action required
    elif category == "praise_or_question":
        outcome_status = "no_change_explained"
        user_message = (
            "Thank you for reaching out and supporting rental housing ownership transparency! "
            "No automated data change was needed for this message. If you were reporting a specific issue "
            "that still needs attention, click the red button below to let a human reviewer know."
        )
        maintainer_instructions = ["FYI only — no data or code change needed."]

    # 4. Linkage report (`unlink_request` / `link_request`) -> run evidence-based evaluator & audit-gated rebuild
    elif category in ("unlink_request", "link_request") and ent_a_val:
        resolved_jur = normalize_jurisdiction(jur or "ct")
        report_kind = "missed_connection" if category == "link_request" else "false_positive"
        target_type = _infer_target_type(ent_a_obj, ent_a_val)
        related_type = _infer_target_type(ent_b_obj, ent_b_val) if ent_b_val else ""

        synthetic_report = {
            "id": fb_id,
            "report_kind": report_kind,
            "jurisdiction": resolved_jur,
            "network_id": str((ent_a_obj or {}).get("id") or ""),
            "network_key": str((ent_a_obj or {}).get("network_key") or ""),
            "network_name": ent_a_val,
            "target_type": target_type,
            "target_value": ent_a_val,
            "target_id": str((ent_a_obj or {}).get("id") or ""),
            "related_target_type": related_type,
            "related_target_value": ent_b_val,
            "related_target_id": str((ent_b_obj or {}).get("id") or ""),
            "bridge_context": {"source": "general_feedback", "feedback_id": fb_id, "entities": entities},
            "reason_code": assessment.get("reason_code") or ("missed_shared_address" if report_kind == "missed_connection" else "wrong_entity"),
            "explanation": desc,
            "evidence_url": evidence_url,
        }

        ensure_reviewer_feedback_tables(conn)
        ensure_linking_rules_tables(conn)
        reload_learned_rules(conn, json_path=json_path)
        eval_outcome = evaluate_single_report(conn, synthetic_report)
        ev_status = eval_outcome.get("status")
        ev_rationale = str(eval_outcome.get("rationale") or "").strip()

        if ev_status == "verified_applied" and eval_outcome.get("rules"):
            if not dry_run:
                # Persist linked audit row in network_error_reports so 1-click Revert works seamlessly
                with conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO network_error_reports (
                            status, report_kind, jurisdiction, network_id, network_key, network_name,
                            target_type, target_value, target_id,
                            related_target_type, related_target_value, related_target_id,
                            bridge_context, reason_code, explanation, evidence_url,
                            reviewer_label, reviewer_email, source_path,
                            evaluation_summary, applied_rules, evaluated_at, resolution_email_sent_at
                        )
                        VALUES (
                            'verified_applied', %s, %s, %s, %s, %s,
                            %s, %s, %s,
                            %s, %s, %s,
                            %s::jsonb, %s, %s, %s,
                            'General Feedback Auto-Bridge', %s, %s,
                            %s::jsonb, %s::jsonb, NOW(), NOW()
                        )
                        RETURNING id
                        """,
                        (
                            report_kind, resolved_jur, synthetic_report["network_id"],
                            synthetic_report["network_key"], ent_a_val,
                            target_type, ent_a_val, synthetic_report["target_id"],
                            related_type, ent_b_val, synthetic_report["related_target_id"],
                            json.dumps(synthetic_report["bridge_context"], default=str),
                            synthetic_report["reason_code"], desc, evidence_url,
                            reviewer_email, page_url[:200],
                            json.dumps({"rationale": ev_rationale, "evidence": eval_outcome.get("evidence")}, default=str),
                            json.dumps(eval_outcome["rules"], default=str),
                        ),
                    )
                    linked_review_report_id = int(cur.fetchone()[0])

                for rspec in eval_outcome["rules"]:
                    upsert_learned_rule(
                        conn,
                        rspec["rule_type"],
                        rspec["rule_key"],
                        rspec.get("rule_value", ""),
                        scope=rspec.get("scope", "global"),
                        discovered_in=f"general_feedback:{fb_id}:{resolved_jur}",
                        evidence={
                            "feedback_id": fb_id,
                            "review_report_id": linked_review_report_id,
                            "jurisdiction": resolved_jur,
                            "rationale": ev_rationale,
                        },
                        json_path=json_path,
                    )
                conn.commit()

            applied_rules = list(eval_outcome["rules"])
            affected_jurs = find_impacted_jurisdictions(conn, applied_rules, resolved_jur)

            audit_passed = True
            if not dry_run and not skip_rebuild:
                rebuild_res = rebuild_jurisdictions(affected_jurs, run_audit=True)
                audit_passed = bool((rebuild_res.get("_audit") or {}).get("ok", True))
                if not audit_passed:
                    logger.error("Audit gate failed for general feedback #%d — rolling back!", fb_id)
                    for rspec in applied_rules:
                        deactivate_learned_rule(
                            conn,
                            rspec["rule_type"],
                            rspec["rule_key"],
                            scope=rspec.get("scope", "global"),
                            json_path=json_path,
                        )
                    rebuild_jurisdictions(affected_jurs, run_audit=False)
                else:
                    for aj in affected_jurs:
                        _clear_stale_kv_cache_for_jur(conn, aj)

            if audit_passed:
                outcome_status = "auto_fixed"
                if linked_review_report_id:
                    revert_url = _build_revert_url(linked_review_report_id)
                    with conn.cursor() as cur:
                        cur.execute(
                            "UPDATE network_error_reports SET affected_jurisdictions = %s::jsonb WHERE id = %s",
                            (json.dumps(affected_jurs), linked_review_report_id),
                        )
                    conn.commit()
                rule_summary = "; ".join(f"{r['rule_type']}='{r['rule_key']}'" for r in applied_rules)
                jurs_str = ", ".join(j.upper() for j in affected_jurs)
                user_message = (
                    f"Our automated public-records check verified your report and applied a generalized linking "
                    f"update ({rule_summary}), then rebuilt and audited affected networks across {jurs_str}.\n\n"
                    f"Public-record evidence: {ev_rationale}"
                )
                maintainer_instructions = [
                    f"No action needed — generalized rule ({rule_summary}) passed audit gates across {jurs_str}.",
                    "Use the 1-click Revert button below only if you want to undo this automated rule.",
                ]
            else:
                outcome_status = "needs_human_review"
                applied_rules = []
                user_message = (
                    "Our automated system tested a generalized fix for your report, but it did not pass our "
                    "safety audit checks, so we rolled it back to prevent unintended changes elsewhere. "
                    "A human reviewer has been notified to inspect this manually."
                )
                maintainer_instructions = [
                    f"Automated rule for feedback #{fb_id} failed post-build audit and was rolled back.",
                    "Inspect the entities and decide whether a narrower linking refinement is appropriate.",
                ]

        elif ev_status == "rejected_unverified":
            outcome_status = "no_change_explained"
            user_message = (
                "Our automated system checked the official public records on file and did not change this network "
                "because the underlying public filings currently corroborate the existing ownership connection.\n\n"
                f"Details: {ev_rationale}\n\n"
                "If you believe those filings are outdated or represent a different entity, click 'No, still not fixed' "
                "below to explain in your own words and a human reviewer will take a look."
            )
            maintainer_instructions = [
                "No action needed right now — anti-weaponization safeguard verified the existing link from public records.",
                "You'll receive an escalation only if the user explains why the public filings are wrong or outdated.",
            ]
        else:
            outcome_status = "needs_human_review"
            user_message = (
                "Our automated system inspected the loaded public records for your report, but could not verify "
                "a safe generalized rule automatically (no changes were made yet).\n\n"
                f"Automated check note: {ev_rationale}\n\n"
                "We've flagged this for review, and you can also click 'No, still not fixed' below to add any extra "
                "context or links in your own words."
            )
            maintainer_instructions = [
                f"Automated linkage check was inconclusive for {resolved_jur.upper()} ({ent_a_val}).",
                f"Automated note: {ev_rationale}",
            ]

    # 5. Data correction / stale cache report
    elif category == "data_correction":
        src_dates = _latest_source_date_for_jur(conn, jur)
        if _CACHE_STALE_RE.search(desc) and jur:
            cleared = 0 if dry_run else _clear_stale_kv_cache_for_jur(conn, jur)
            if cleared > 0:
                outcome_status = "auto_fixed"
                user_message = (
                    f"We refreshed {cleared} cached summary view(s) for {jur.upper()} so the site displays our latest "
                    f"loaded official public records"
                    + (f" (latest synced sources: {src_dates})." if src_dates else ".")
                )
                maintainer_instructions = [
                    f"No action needed — cleared {cleared} stale kv_cache entries for {jur.upper()}.",
                ]
            else:
                outcome_status = "no_change_explained"
                user_message = (
                    f"We checked our live database for {jur.upper() or 'this jurisdiction'} — no stale cache entries were blocking "
                    "updates. Because They Own WHAT?? reflects official municipal/county tax rolls and corporate registries "
                    "directly without hand-editing records, changes appear as soon as the official agency publishes them"
                    + (f" (latest official sync on file: {src_dates})." if src_dates else ".")
                )
                maintainer_instructions = [
                    "No action required unless user escalates with an official newer record URL.",
                ]
        else:
            outcome_status = "no_change_explained"
            user_message = (
                "Because They Own WHAT?? displays records directly from official county tax rolls, corporate registries, "
                "and municipal enforcement feeds (without manual overrides), no automated edit was made"
                + (f" (latest official sync on file for {jur.upper()}: {src_dates})." if src_dates else ".")
                + " If the official public source already shows corrected data that our site hasn't picked up yet, "
                "click 'No, still not fixed' below and share the detail or link for human review."
            )
            maintainer_instructions = [
                "No action required unless user escalates — explained source-only official-roll policy to user.",
            ]

    # 6. Missing data / UI bug / general feature request
    else:
        outcome_status = "needs_human_review"
        user_message = (
            "Our automated system reviewed your feedback, but this type of request cannot be resolved by an automated "
            "data rule alone, so no automatic changes were made. We've logged it for review—click 'No, still not fixed' "
            "below if you'd like to add more detail for a human reviewer."
        )
        maintainer_instructions = [
            f"Category '{category}' ({jur.upper() or 'general'}) requires human/engineering review.",
            f"Summary: {assessment.get('plain_english_summary') or desc[:200]}",
        ]

    # Persist assessment result in DB
    summary_payload = {
        "assessment": assessment,
        "outcome_status": outcome_status,
        "user_message": user_message,
        "applied_rules": applied_rules,
        "affected_jurisdictions": affected_jurs,
        "revert_url": revert_url,
    }
    if not dry_run:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE user_feedback
                SET assessment_status = %s,
                    assessment_summary = %s::jsonb,
                    jurisdiction = CASE WHEN COALESCE(jurisdiction, '') = '' THEN %s ELSE jurisdiction END,
                    linked_review_report_id = COALESCE(%s, linked_review_report_id),
                    status = CASE WHEN %s = 'auto_fixed' THEN 'auto_resolved' ELSE status END,
                    assessed_at = NOW()
                WHERE id = %s
                """,
                (
                    outcome_status,
                    json.dumps(summary_payload, default=str),
                    jur.upper(),
                    linked_review_report_id,
                    outcome_status,
                    fb_id,
                ),
            )
        conn.commit()

    # Step (c): Send emails to BOTH user (if email provided) and maintainers (salmunk@gmail.com + salmun@storrsmagic.org)
    emailed_user = False
    emailed_admin = False
    if not dry_run:
        if reviewer_email:
            emailed_user = send_resolution_user_email(
                reviewer_email,
                source="general",
                record_id=fb_id,
                outcome_status=outcome_status,
                what_changed=user_message,
                original_summary=desc,
                view_url=page_url,
                missing_info_items=assessment.get("missing_details") if outcome_status == "insufficient_info" else None,
            )
            if emailed_user:
                with conn.cursor() as cur:
                    cur.execute("UPDATE user_feedback SET resolution_email_sent_at = NOW() WHERE id = %s", (fb_id,))
                conn.commit()

        emailed_admin = send_resolution_maintainer_email(
            source="general",
            record_id=fb_id,
            outcome_status=outcome_status,
            report_type=str(row.get("report_type") or category),
            jurisdiction=jur,
            description=desc,
            what_changed=user_message,
            reviewer_email=reviewer_email,
            user_notified=emailed_user,
            applied_rules=applied_rules,
            revert_url=revert_url,
            view_url=page_url,
            instructions=maintainer_instructions,
        )

    logger.info(
        "Processed user_feedback #%d [%s/%s] -> %s (emailed_user=%s, emailed_admin=%s)",
        fb_id, category, jur or "?", outcome_status, emailed_user, emailed_admin,
    )
    return {
        "id": fb_id,
        "status": outcome_status,
        "emailed_user": emailed_user,
        "emailed_admin": emailed_admin,
        "applied_rules": len(applied_rules),
    }


def notify_evaluated_review_reports(conn, *, dry_run: bool = False, limit: int = 50) -> int:
    """Send user outcome emails (with Fixed / Not Fixed buttons) + maintainer outcome emails
    for any evaluated `network_error_reports` rows that haven't been emailed yet."""
    ensure_reviewer_feedback_tables(conn)
    ensure_review_report_followup_columns(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT * FROM network_error_reports
            WHERE status IN ('verified_applied', 'rejected_unverified', 'needs_human_review')
              AND resolution_email_sent_at IS NULL
              AND evaluated_at IS NOT NULL
              AND created_at > NOW() - INTERVAL '14 days'
            ORDER BY evaluated_at ASC
            LIMIT %s
            """,
            (int(limit),),
        )
        rows = cur.fetchall()

    sent_count = 0
    for rep in rows:
        rep_id = int(rep["id"])
        status = str(rep.get("status") or "")
        jur = str(rep.get("jurisdiction") or "")
        reviewer_email = str(rep.get("reviewer_email") or "").strip()
        eval_sum = rep.get("evaluation_summary") if isinstance(rep.get("evaluation_summary"), dict) else {}
        applied_rules = rep.get("applied_rules") if isinstance(rep.get("applied_rules"), list) else []
        rationale = str(eval_sum.get("rationale") or "").strip()
        desc = str(rep.get("explanation") or f"{rep.get('target_type')}: {rep.get('target_value')}")
        view_url = f"{get_public_base_url()}{rep.get('source_path')}" if rep.get("source_path") else ""
        revert_url = _build_revert_url(rep_id) if (status == "verified_applied" and applied_rules) else ""
        freshness = ((eval_sum.get("evidence") or {}) if isinstance(eval_sum.get("evidence"), dict) else {}).get("source_freshness") or {}
        snapshot_note = next(
            (str(((src or {}).get("vintage") or {}).get("note") or "") for src in (freshness.get("sources") or {}).values()
             if ((src or {}).get("vintage") or {}).get("note")),
            "",
        )
        fr_refresh = freshness.get("refresh") if isinstance(freshness.get("refresh"), dict) else {}
        refresh_note = f"{fr_refresh.get('status')}: {fr_refresh.get('message')}" if fr_refresh.get("status") else ""

        if status == "verified_applied":
            rule_desc = "; ".join(f"{r.get('rule_type')}='{r.get('rule_key')}'" for r in applied_rules)
            what_changed = (
                f"Our automated system verified your report against public records, applied a generalized rule "
                f"({rule_desc}), and rebuilt affected networks.\n\nEvidence: {rationale}"
            )
            outcome_key = "auto_fixed"
        elif status == "rejected_unverified":
            what_changed = (
                f"Our automated system checked the official public records on file and did not alter this network.\n\n"
                f"Reason: {rationale}"
            )
            outcome_key = "no_change_explained"
        else:
            what_changed = (
                f"Our automated system inspected your report, but no safe generalized rule could be applied "
                f"automatically (queued for human review).\n\nDetails: {rationale}"
            )
            outcome_key = "needs_human_review"

        if dry_run:
            sent_count += 1
            continue

        emailed_user = False
        if reviewer_email:
            emailed_user = send_resolution_user_email(
                reviewer_email,
                source="review",
                record_id=rep_id,
                outcome_status=outcome_key,
                what_changed=what_changed,
                original_summary=desc,
                view_url=view_url,
            )

        send_resolution_maintainer_email(
            source="review",
            record_id=rep_id,
            outcome_status=outcome_key,
            report_type=str(rep.get("report_kind") or "false_positive"),
            jurisdiction=jur,
            description=desc,
            what_changed=what_changed,
            reviewer_email=reviewer_email,
            user_notified=emailed_user,
            applied_rules=applied_rules,
            revert_url=revert_url,
            view_url=view_url,
            snapshot_note=snapshot_note,
            refresh_note=refresh_note,
        )

        with conn.cursor() as cur:
            cur.execute("UPDATE network_error_reports SET resolution_email_sent_at = NOW() WHERE id = %s", (rep_id,))
        conn.commit()
        sent_count += 1

    return sent_count


def run_feedback_sweep(
    conn,
    *,
    feedback_id: Optional[int] = None,
    process_review_queue: bool = True,
    dry_run: bool = False,
    skip_rebuild: bool = False,
    limit: int = 30,
) -> Dict[str, Any]:
    ensure_user_feedback_columns(conn)
    ensure_reviewer_feedback_tables(conn)
    ensure_review_report_followup_columns(conn)

    # Acquire advisory lock so concurrent API triggers & 15-min sweeps never duplicate work/emails
    got_lock = False
    with conn.cursor() as cur:
        for _ in range(10 if feedback_id is not None else 1):
            cur.execute("SELECT pg_try_advisory_lock(%s)", (ADVISORY_LOCK_KEY,))
            if cur.fetchone()[0]:
                got_lock = True
                break
            time.sleep(1.5)
    if not got_lock:
        logger.info("Another feedback processor run holds the advisory lock; exiting cleanly.")
        return {"locked": True, "general_processed": 0, "review_processed": 0}

    try:
        general_results: List[Dict[str, Any]] = []
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            if feedback_id is not None:
                cur.execute(
                    "SELECT * FROM user_feedback WHERE id = %s AND assessment_status = 'pending'",
                    (int(feedback_id),),
                )
            else:
                cur.execute(
                    """
                    SELECT * FROM user_feedback
                    WHERE assessment_status = 'pending'
                      AND created_at > NOW() - INTERVAL '14 days'
                    ORDER BY created_at ASC
                    LIMIT %s
                    """,
                    (int(limit),),
                )
            pending_general = cur.fetchall()

        for row in pending_general:
            general_results.append(
                _process_single_user_feedback(
                    conn,
                    dict(row),
                    dry_run=dry_run,
                    skip_rebuild=skip_rebuild,
                )
            )

        review_summary: Dict[str, Any] = {"processed": 0}
        review_notified = 0
        if process_review_queue and feedback_id is None:
            review_summary = process_pending_reports(
                conn,
                dry_run=dry_run,
                skip_rebuild=skip_rebuild,
                limit=limit,
            )
            review_notified = notify_evaluated_review_reports(conn, dry_run=dry_run, limit=limit)

        return {
            "locked": False,
            "general_processed": len(general_results),
            "general_results": general_results,
            "review_processed": int(review_summary.get("processed", 0)),
            "review_notified": review_notified,
        }
    finally:
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT pg_advisory_unlock(%s)", (ADVISORY_LOCK_KEY,))
            conn.commit()
        except Exception:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Automated feedback assessor, fixer, and email notifier")
    parser.add_argument("--feedback-id", type=int, default=None, help="Process a specific user_feedback ID immediately.")
    parser.add_argument("--skip-review-queue", action="store_true", help="Only process user_feedback, skip network_error_reports.")
    parser.add_argument("--dry-run", action="store_true", help="Assess without mutating DB or sending emails.")
    parser.add_argument("--skip-rebuild", action="store_true", help="Apply rules without rebuilding networks.")
    parser.add_argument("--limit", type=int, default=30)
    args = parser.parse_args()

    conn = psycopg2.connect(_db_url())
    try:
        res = run_feedback_sweep(
            conn,
            feedback_id=args.feedback_id,
            process_review_queue=not args.skip_review_queue,
            dry_run=args.dry_run,
            skip_rebuild=args.skip_rebuild,
            limit=args.limit,
        )
        logger.info("Feedback processing summary: %s", json.dumps(res, default=str))
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
