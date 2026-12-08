from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Optional, List, Dict, Any, Tuple
from collections import defaultdict, deque
from datetime import datetime, timezone
from urllib.parse import urlencode
import hashlib
import html as html_lib
import json
import logging
import os
import re
import smtplib
import subprocess
import sys
import threading
import time
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

from api.audit_review_routes import CSP_HEADER, sign_review_token, verify_review_token
from api.db import get_db_connection
from fastapi import APIRouter, HTTPException, Depends, Query, Request
from fastapi.responses import HTMLResponse, Response
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

# Load .env file if available
env_path = os.path.join(os.path.dirname(__file__), "..", ".env")
if os.path.exists(env_path):
    load_dotenv(env_path)
else:
    load_dotenv()

logger = logging.getLogger(__name__)
router = APIRouter()

# ---------------------------------------------------------------------------
# Email config (set in .env)
# ---------------------------------------------------------------------------
MAINTAINER_ESCALATION_RECIPIENTS = (
    "salmunk@gmail.com",
    "salmun@storrsmagic.org",
)
REQUIRED_FEEDBACK_RECIPIENTS = (
    "salmun@storrsmagic.org",
    "salmunk@gmail.com",
    "me@salmun.net",
)
FEEDBACK_AUTO_REPLY_MESSAGE = (
    "If our constantly-improving automated system has enough information from your feedback request, "
    "the changes will be made automatically and you'll receive an email (if provided — optional) "
    "that describes what changed (or why nothing was changed) and asks whether you now think it's fixed or not."
)
_EMAIL_EXTRACT_RE = re.compile(r"\b([A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,})\b")
_INTERNAL_ALERT_EMAILS = frozenset(addr.lower() for addr in REQUIRED_FEEDBACK_RECIPIENTS)

ALERT_EMAIL_TO   = os.environ.get("ALERT_EMAIL_TO", ", ".join(REQUIRED_FEEDBACK_RECIPIENTS))
ALERT_EMAIL_FROM = (os.environ.get("ALERT_EMAIL_FROM", "salmunk@gmail.com") or "").strip()
ALERT_EMAIL_PASS = "".join((os.environ.get("ALERT_EMAIL_PASS", "") or "").split())   # Gmail App Password

# Per-IP sliding-window spam guard for open /api/feedback submissions
_FEEDBACK_RATE_WINDOW_SEC = 3600
_FEEDBACK_RATE_MAX_PER_HOUR = 25
_FEEDBACK_RATE_BUCKETS: Dict[str, deque] = defaultdict(deque)


def get_public_base_url() -> str:
    return (os.environ.get("PUBLIC_BASE_URL") or "https://theyownwhat.net").strip().rstrip("/")


def extract_valid_email(*candidates: Optional[str], allow_internal: bool = False) -> str:
    """Extract the first syntactically valid, header-safe email address from candidate strings."""
    for raw in candidates:
        text = str(raw or "").strip()
        if not text:
            continue
        for match in _EMAIL_EXTRACT_RE.finditer(text):
            addr = match.group(1).strip()
            if "\r" in addr or "\n" in addr or len(addr) > 200:
                continue
            if not allow_internal and addr.lower() in _INTERNAL_ALERT_EMAILS:
                continue
            return addr
    return ""


def get_feedback_recipients(extra_recipients: Optional[List[str]] = None) -> List[str]:
    """Return deduplicated feedback notification recipients, always including salmun@storrsmagic.org and salmunk@gmail.com."""
    raw_to = os.environ.get("ALERT_EMAIL_TO", ALERT_EMAIL_TO) or ""
    candidates: List[str] = []
    for addr in raw_to.split(","):
        cleaned = addr.strip()
        if cleaned:
            candidates.append(cleaned)
    candidates.extend(REQUIRED_FEEDBACK_RECIPIENTS)
    if extra_recipients:
        for addr in extra_recipients:
            cleaned = (addr or "").strip()
            if cleaned:
                candidates.append(cleaned)

    deduped: List[str] = []
    seen = set()
    for addr in candidates:
        key = addr.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(addr)
    return deduped


def _smtp_dispatch(
    subject: str,
    text_body: str,
    to_list: List[str],
    *,
    html_body: Optional[str] = None,
    reply_to: Optional[str] = None,
) -> bool:
    """Low-level SMTP sender shared by admin alerts, auto-replies, and resolution/escalation emails."""
    if str(os.environ.get("DISABLE_FEEDBACK_EMAILS", "")).strip().lower() in ("1", "true", "yes"):
        return False

    smtp_host = (os.environ.get("SMTP_HOST", "smtp.gmail.com") or "smtp.gmail.com").strip()
    smtp_from = (os.environ.get("ALERT_EMAIL_FROM", ALERT_EMAIL_FROM) or "").strip()
    smtp_pass = "".join((os.environ.get("ALERT_EMAIL_PASS", ALERT_EMAIL_PASS) or "").split())
    if not smtp_from or not smtp_pass:
        logger.warning("Email skipped: ALERT_EMAIL_FROM / ALERT_EMAIL_PASS not configured.")
        return False
    if not to_list:
        return False

    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject.replace("\r", " ").replace("\n", " ")
        msg["From"] = smtp_from
        msg["To"] = ", ".join(to_list)
        if reply_to and "\r" not in reply_to and "\n" not in reply_to:
            msg["Reply-To"] = reply_to
        msg.attach(MIMEText(text_body, "plain", "utf-8"))
        if html_body:
            msg.attach(MIMEText(html_body, "html", "utf-8"))

        try:
            with smtplib.SMTP(smtp_host, 587, timeout=15) as server:
                server.ehlo()
                server.starttls()
                server.ehlo()
                server.login(smtp_from, smtp_pass)
                server.sendmail(smtp_from, to_list, msg.as_string())
        except smtplib.SMTPAuthenticationError:
            raise
        except Exception:
            with smtplib.SMTP_SSL(smtp_host, 465, timeout=15) as server:
                server.ehlo()
                server.login(smtp_from, smtp_pass)
                server.sendmail(smtp_from, to_list, msg.as_string())
        return True
    except Exception as exc:
        # Never let email failure surface to the user
        logger.warning("Email send failed (%s): %s", subject, exc)
        return False


def send_feedback_notification_email(
    subject: str,
    text_body: str,
    *,
    html_body: Optional[str] = None,
    recipients: Optional[List[str]] = None,
    reply_to: Optional[str] = None,
) -> bool:
    """Send an admin feedback notification email via configured SMTP. Returns True if sent."""
    to_list = get_feedback_recipients(recipients)
    return _smtp_dispatch(subject, text_body, to_list, html_body=html_body, reply_to=reply_to)


def spawn_feedback_notification_email(
    subject: str,
    text_body: str,
    *,
    html_body: Optional[str] = None,
    recipients: Optional[List[str]] = None,
    reply_to: Optional[str] = None,
) -> None:
    """Fire-and-forget background email dispatch so HTTP responses are never blocked."""
    threading.Thread(
        target=send_feedback_notification_email,
        args=(subject, text_body),
        kwargs={"html_body": html_body, "recipients": recipients, "reply_to": reply_to},
        daemon=True,
    ).start()


# ---------------------------------------------------------------------------
# Idempotent Schema Helpers (lock-free once columns exist)
# ---------------------------------------------------------------------------
_USER_FEEDBACK_SCHEMA_READY = False
_REVIEW_FOLLOWUP_SCHEMA_READY = False

_USER_FEEDBACK_REQUIRED_COLS = (
    ("reviewer_email", "TEXT NOT NULL DEFAULT ''"),
    ("auto_reply_sent_at", "TIMESTAMPTZ"),
    ("evidence_url", "TEXT NOT NULL DEFAULT ''"),
    ("page_url", "TEXT NOT NULL DEFAULT ''"),
    ("jurisdiction", "TEXT NOT NULL DEFAULT ''"),
    ("assessment_status", "TEXT NOT NULL DEFAULT 'pending'"),
    ("assessment_summary", "JSONB NOT NULL DEFAULT '{}'::jsonb"),
    ("assessed_at", "TIMESTAMPTZ"),
    ("resolution_email_sent_at", "TIMESTAMPTZ"),
    ("user_followup_status", "TEXT NOT NULL DEFAULT ''"),
    ("user_followup_note", "TEXT NOT NULL DEFAULT ''"),
    ("user_followup_at", "TIMESTAMPTZ"),
    ("linked_review_report_id", "BIGINT"),
)

_REVIEW_FOLLOWUP_REQUIRED_COLS = (
    ("resolution_email_sent_at", "TIMESTAMPTZ"),
    ("user_followup_status", "TEXT NOT NULL DEFAULT ''"),
    ("user_followup_note", "TEXT NOT NULL DEFAULT ''"),
    ("user_followup_at", "TIMESTAMPTZ"),
)


def ensure_user_feedback_columns(conn) -> None:
    """Idempotently add automated-assessment and user follow-up columns to `user_feedback`
    without acquiring ALTER TABLE locks once columns already exist."""
    global _USER_FEEDBACK_SCHEMA_READY
    if _USER_FEEDBACK_SCHEMA_READY:
        return
    with conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'user_feedback'
            """
        )
        existing = {r[0] for r in cursor.fetchall()}
        missing = [(c, d) for c, d in _USER_FEEDBACK_REQUIRED_COLS if c not in existing]
        if missing:
            for col_name, col_def in missing:
                cursor.execute(f"ALTER TABLE user_feedback ADD COLUMN IF NOT EXISTS {col_name} {col_def}")
            conn.commit()
    _USER_FEEDBACK_SCHEMA_READY = True


def ensure_review_report_followup_columns(conn) -> None:
    """Idempotently add resolution-email & user-confirmation columns to `network_error_reports`
    without acquiring ALTER TABLE locks once columns already exist."""
    global _REVIEW_FOLLOWUP_SCHEMA_READY
    if _REVIEW_FOLLOWUP_SCHEMA_READY:
        return
    with conn.cursor() as cursor:
        cursor.execute("SELECT to_regclass('public.network_error_reports') IS NOT NULL")
        if not cursor.fetchone()[0]:
            return
        cursor.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_schema = 'public' AND table_name = 'network_error_reports'
            """
        )
        existing = {r[0] for r in cursor.fetchall()}
        missing = [(c, d) for c, d in _REVIEW_FOLLOWUP_REQUIRED_COLS if c not in existing]
        if missing:
            for col_name, col_def in missing:
                cursor.execute(f"ALTER TABLE network_error_reports ADD COLUMN IF NOT EXISTS {col_name} {col_def}")
            conn.commit()
    _REVIEW_FOLLOWUP_SCHEMA_READY = True


# ---------------------------------------------------------------------------
# Signed Follow-Up URLs (Prefetch-Safe GET Form -> POST)
# ---------------------------------------------------------------------------
def build_feedback_followup_url(
    source: str,
    record_id: int,
    *,
    choice: str = "fixed",
    reviewer_email: str = "",
    base_url: Optional[str] = None,
    ttl_days: int = 45,
) -> str:
    """Build an HMAC-signed URL allowing a reporter to confirm a fix or escalate to human review."""
    clean_source = "review" if str(source).strip().lower() == "review" else "general"
    clean_choice = "not_fixed" if str(choice).strip().lower() == "not_fixed" else "fixed"
    item_key = f"feedback-followup:{clean_source}:{int(record_id)}"
    token = sign_review_token(
        item_key,
        reviewer=reviewer_email or "feedback-reporter",
        ttl_days=ttl_days,
    )
    root = (base_url or get_public_base_url()).rstrip("/")
    qs = urlencode(
        {
            "source": clean_source,
            "id": int(record_id),
            "choice": clean_choice,
            "token": token,
        }
    )
    return f"{root}/api/feedback/followup?{qs}"


# ---------------------------------------------------------------------------
# Email Formatters & Senders
# ---------------------------------------------------------------------------
def format_reviewer_auto_reply_email(
    *,
    reference_id: int,
    event_label: str = "Feedback",
    summary: str = "",
) -> Tuple[str, str, str]:
    """Build (subject, text_body, html_body) for the immediate receipt confirmation."""
    subject = f"[They Own WHAT?] Feedback received (#{int(reference_id)})"
    clean_summary = " ".join(str(summary or "").strip().split())[:240]
    summary_line_txt = f"\nReference: #{int(reference_id)} ({event_label})" + (
        f" — {clean_summary}" if clean_summary else ""
    )
    text_body = (
        f"{FEEDBACK_AUTO_REPLY_MESSAGE}\n"
        f"{summary_line_txt}\n\n"
        "Thank you for helping improve rental housing ownership transparency.\n"
        f"{get_public_base_url()}\n"
    )
    summary_html = (
        f"<p style='font-size:13px;color:#475569;margin:12px 0 0;'>"
        f"<strong>Reference:</strong> #{int(reference_id)} ({html_lib.escape(event_label)})"
        + (f" &mdash; {html_lib.escape(clean_summary)}" if clean_summary else "")
        + "</p>"
    )
    html_body = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #0f172a; max-width: 600px;">
      <p style="font-size: 15px; line-height: 1.55; margin: 0 0 12px;">
        {html_lib.escape(FEEDBACK_AUTO_REPLY_MESSAGE, quote=False)}
      </p>
      {summary_html}
      <p style="font-size: 12px; color: #64748b; margin-top: 18px;">
        Thank you for helping improve rental housing ownership transparency.<br>
        <a href="{html_lib.escape(get_public_base_url())}">{html_lib.escape(get_public_base_url())}</a>
      </p>
    </div>
    """
    return subject, text_body, html_body


def send_reviewer_auto_reply_email(
    to_email: str,
    *,
    reference_id: int,
    event_label: str = "Feedback",
    summary: str = "",
) -> bool:
    """Send the immediate feedback receipt auto-reply strictly to the submitting user's email."""
    clean_to = extract_valid_email(to_email)
    if not clean_to:
        return False
    subject, text_body, html_body = format_reviewer_auto_reply_email(
        reference_id=reference_id,
        event_label=event_label,
        summary=summary,
    )
    return _smtp_dispatch(
        subject,
        text_body,
        [clean_to],
        html_body=html_body,
        reply_to="salmun@storrsmagic.org",
    )


def spawn_reviewer_auto_reply_email(
    to_email: str,
    *,
    reference_id: int,
    event_label: str = "Feedback",
    summary: str = "",
) -> None:
    """Fire-and-forget auto-reply email to a user who left an email address."""
    clean_to = extract_valid_email(to_email)
    if not clean_to:
        return
    threading.Thread(
        target=send_reviewer_auto_reply_email,
        args=(clean_to,),
        kwargs={
            "reference_id": reference_id,
            "event_label": event_label,
            "summary": summary,
        },
        daemon=True,
    ).start()


def format_resolution_user_email(
    *,
    source: str,
    record_id: int,
    outcome_status: str,
    what_changed: str,
    original_summary: str = "",
    reviewer_email: str = "",
    view_url: str = "",
    missing_info_items: Optional[List[str]] = None,
    base_url: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Build (subject, text_body, html_body) describing what changed (or why nothing changed)
    and asking the user to confirm whether it's fixed or explain what's still wrong."""
    is_fixed = outcome_status in ("auto_fixed", "verified_applied")
    is_insufficient = outcome_status == "insufficient_info"

    if is_fixed:
        headline = "We automatically updated our system based on your feedback"
        subj_tag = "Automated Update Applied"
        badge_bg = "#ecfdf5"
        badge_fg = "#065f46"
        badge_border = "#a7f3d0"
    elif is_insufficient:
        headline = "We need a little more detail to fix this automatically"
        subj_tag = "More Info Needed"
        badge_bg = "#fffbeb"
        badge_fg = "#92400e"
        badge_border = "#fde68a"
    else:
        headline = "Update on your feedback — no automated change was made"
        subj_tag = "Automated Review Complete"
        badge_bg = "#f8fafc"
        badge_fg = "#334155"
        badge_border = "#cbd5e1"

    subject = f"[They Own WHAT?] {subj_tag} (Feedback #{int(record_id)})"
    fixed_url = build_feedback_followup_url(
        source, record_id, choice="fixed", reviewer_email=reviewer_email, base_url=base_url
    )
    not_fixed_url = build_feedback_followup_url(
        source, record_id, choice="not_fixed", reviewer_email=reviewer_email, base_url=base_url
    )
    clean_orig = " ".join(str(original_summary or "").strip().split())[:260]
    missing_items = [str(x).strip() for x in (missing_info_items or []) if str(x).strip()]

    missing_txt = ""
    missing_html = ""
    if missing_items:
        missing_txt = "\nDetails that would help us fix this:\n" + "\n".join(f"  - {m}" for m in missing_items) + "\n"
        missing_html = (
            "<div style='margin:14px 0;padding:12px 14px;background:#fffbeb;border:1px solid #fde68a;border-radius:10px;'>"
            "<strong style='font-size:13px;color:#92400e;'>Details that would help us fix this:</strong>"
            "<ul style='margin:6px 0 0;padding-left:18px;font-size:13px;color:#78350f;'>"
            + "".join(f"<li>{html_lib.escape(m)}</li>" for m in missing_items)
            + "</ul></div>"
        )

    view_txt = f"\nCheck it live: {view_url}\n" if view_url else ""
    view_html = (
        f"<p style='margin:14px 0 0;font-size:13px;'>"
        f"<a href='{html_lib.escape(view_url)}' style='color:#2563eb;font-weight:700;'>Open They Own WHAT?? to verify the update &rarr;</a></p>"
        if view_url
        else ""
    )

    text_body = (
        f"{headline}\n"
        f"Reference: Feedback #{int(record_id)}\n"
        + (f"Your request: {clean_orig}\n" if clean_orig else "")
        + "\nWhat happened:\n"
        f"{what_changed}\n"
        f"{missing_txt}"
        f"{view_txt}\n"
        "Does this look fixed now?\n"
        f"  - YES, it's fixed: {fixed_url}\n"
        f"  - NO, still not fixed (explain in your own words for human review): {not_fixed_url}\n\n"
        "If you choose 'No', you can explain what's still wrong in your own words and a human reviewer will follow up with you.\n"
    )

    html_body = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;max-width:620px;line-height:1.55;">
      <div style="padding:14px 16px;border-radius:12px;background:{badge_bg};border:1px solid {badge_border};margin-bottom:16px;">
        <div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:0.06em;color:{badge_fg};">
          Feedback #{int(record_id)} &middot; {html_lib.escape(subj_tag)}
        </div>
        <h2 style="margin:4px 0 0;font-size:18px;color:#0f172a;">{html_lib.escape(headline)}</h2>
      </div>
      {"<p style='font-size:13px;color:#475569;margin:0 0 12px;'><strong>Your request:</strong> " + html_lib.escape(clean_orig) + "</p>" if clean_orig else ""}
      <div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:14px 16px;font-size:14px;white-space:pre-wrap;">{html_lib.escape(what_changed)}</div>
      {missing_html}
      {view_html}
      <div style="margin-top:20px;padding-top:16px;border-top:1px solid #e2e8f0;">
        <p style="margin:0 0 12px;font-size:14px;font-weight:700;color:#0f172a;">
          Do you think this issue is fixed now?
        </p>
        <div style="display:flex;flex-wrap:wrap;gap:10px;">
          <a href="{html_lib.escape(fixed_url)}" style="display:inline-block;padding:10px 16px;border-radius:8px;background:#059669;color:#ffffff;text-decoration:none;font-weight:700;font-size:13px;margin-right:8px;margin-bottom:8px;">
            Yes, it looks fixed
          </a>
          <a href="{html_lib.escape(not_fixed_url)}" style="display:inline-block;padding:10px 16px;border-radius:8px;background:#e11d48;color:#ffffff;text-decoration:none;font-weight:700;font-size:13px;margin-bottom:8px;">
            No, still not fixed (explain in my own words)
          </a>
        </div>
        <p style="margin:10px 0 0;font-size:12px;color:#64748b;">
          If it&rsquo;s still not fixed, click the red button to explain what&rsquo;s wrong in your own words&mdash;your note will go directly to a human reviewer and we&rsquo;ll get back to you.
        </p>
      </div>
    </div>
    """
    return subject, text_body, html_body


def send_resolution_user_email(
    to_email: str,
    *,
    source: str,
    record_id: int,
    outcome_status: str,
    what_changed: str,
    original_summary: str = "",
    view_url: str = "",
    missing_info_items: Optional[List[str]] = None,
    base_url: Optional[str] = None,
) -> bool:
    """Send the automated outcome + fixed/not-fixed confirmation email strictly to the submitting user."""
    clean_to = extract_valid_email(to_email)
    if not clean_to:
        return False
    subject, text_body, html_body = format_resolution_user_email(
        source=source,
        record_id=record_id,
        outcome_status=outcome_status,
        what_changed=what_changed,
        original_summary=original_summary,
        reviewer_email=clean_to,
        view_url=view_url,
        missing_info_items=missing_info_items,
        base_url=base_url,
    )
    return _smtp_dispatch(
        subject,
        text_body,
        [clean_to],
        html_body=html_body,
        reply_to="salmun@storrsmagic.org",
    )


def build_admin_dashboard_item_url(source: str, record_id: int) -> str:
    """Direct link to this item's card on the Renter Toolkit admin dashboard (TOW tab)."""
    base = (os.environ.get("ADMIN_DASHBOARD_URL") or "https://admin.renter.help").strip().rstrip("/")
    prefix = "review-report" if str(source or "").strip().lower() == "review" else "user-feedback"
    return f"{base}/#tow-{prefix}-{int(record_id)}"


def _dashboard_button_html(url: str) -> str:
    if not url:
        return ""
    return (
        f"<p style='margin:0 0 14px;'><a href='{html_lib.escape(url)}' style='display:inline-block;padding:8px 14px;"
        "border-radius:8px;background:#1e293b;color:#f8fafc;text-decoration:none;font-weight:700;font-size:12px;'>"
        "Open in Admin Dashboard &rarr;</a></p>"
    )


def _snapshot_note_html(note: str) -> str:
    if not note:
        return ""
    return (
        "<div style='background:#fefce8;border:1px solid #fde68a;border-radius:10px;padding:10px 14px;margin-bottom:14px;"
        "font-size:13px;color:#854d0e;'><strong style='text-transform:uppercase;font-size:11px;letter-spacing:0.05em;'>"
        f"Snapshot data</strong><br/>{html_lib.escape(note)}</div>"
    )


def format_resolution_maintainer_email(
    *,
    source: str,
    record_id: int,
    outcome_status: str,
    report_type: str,
    jurisdiction: str,
    description: str,
    what_changed: str,
    reviewer_email: str = "",
    user_notified: bool = False,
    applied_rules: Optional[List[Dict[str, Any]]] = None,
    revert_url: str = "",
    view_url: str = "",
    instructions: Optional[List[str]] = None,
    dashboard_url: Optional[str] = None,
    snapshot_note: str = "",
    refresh_note: str = "",
) -> Tuple[str, str, str]:
    """Build a concise, action-oriented update email for salmunk@gmail.com and salmun@storrsmagic.org."""
    if dashboard_url is None:
        dashboard_url = build_admin_dashboard_item_url(source, record_id)
    is_fixed = outcome_status in ("auto_fixed", "verified_applied")
    needs_human = outcome_status == "needs_human_review"

    if is_fixed:
        status_label = "AUTO-FIXED (No action required)"
        subject = f"[They Own WHAT?] Auto-Fixed Feedback #{int(record_id)} ({jurisdiction.upper() or 'ALL'})"
        banner_bg, banner_fg = "#ecfdf5", "#065f46"
    elif needs_human:
        status_label = "NEEDS HUMAN REVIEW"
        subject = f"[They Own WHAT?] Human Review Needed — Feedback #{int(record_id)} ({jurisdiction.upper() or 'ALL'})"
        banner_bg, banner_fg = "#fff7ed", "#9a3412"
    else:
        status_label = f"AUTO-ASSESSED ({outcome_status}) — No action required unless user escalates"
        subject = f"[They Own WHAT?] Feedback #{int(record_id)} Assessed ({outcome_status})"
        banner_bg, banner_fg = "#f8fafc", "#334155"

    default_instructions: List[str] = []
    if is_fixed:
        default_instructions.append("No action required — automated fix passed verification and user was sent a confirmation link." if user_notified else "No action required — automated fix passed verification (user did not leave an email).")
        if revert_url:
            default_instructions.append(f"If the automated rule looks too broad, use the 1-click Revert link below.")
    elif needs_human:
        default_instructions.append("Review the summary below and inspect the affected entity/page.")
        if reviewer_email:
            default_instructions.append(f"Reply directly to this email (Reply-To is set to {reviewer_email}) once addressed.")
        else:
            default_instructions.append("User did not provide an email address; no reply needed once fixed.")
    else:
        default_instructions.append("No action needed right now — user received an explanation and can click 'Still not fixed' to escalate if needed." if user_notified else "No action needed right now (no user email provided; logged for pattern tracking).")

    instr_list = [x for x in (instructions or default_instructions) if x]
    rules = applied_rules or []
    rules_txt = ""
    rules_html = ""
    if rules:
        rules_txt = "\nApplied generalized rule(s):\n" + "\n".join(
            f"  - {r.get('rule_type')}: {r.get('rule_key')} ({r.get('scope', 'global')})" for r in rules
        ) + "\n"
        rules_html = (
            "<h3 style='margin:14px 0 6px;font-size:14px;'>Applied Generalized Rule(s)</h3><ul style='margin:0;padding-left:18px;font-size:13px;'>"
            + "".join(
                f"<li><code>{html_lib.escape(str(r.get('rule_type') or ''))}</code>: "
                f"<strong>{html_lib.escape(str(r.get('rule_key') or ''))}</strong></li>"
                for r in rules
            )
            + "</ul>"
        )

    revert_txt = f"\n1-Click Revert (if needed): {revert_url}\n" if revert_url else ""
    revert_html = (
        f"<p style='margin:14px 0 0;'><a href='{html_lib.escape(revert_url)}' style='display:inline-block;padding:8px 14px;border-radius:8px;background:#fef2f2;border:1px solid #fecaca;color:#b91c1c;text-decoration:none;font-weight:700;font-size:12px;'>1-Click Revert Automated Rule</a></p>"
        if revert_url
        else ""
    )
    view_txt = f"Entity/Page URL: {view_url}\n" if view_url else ""
    view_html = (
        f"<tr><td style='padding:4px 10px 4px 0;color:#475569;'><strong>Link</strong></td><td><a href='{html_lib.escape(view_url)}'>{html_lib.escape(view_url)}</a></td></tr>"
        if view_url
        else ""
    )

    text_body = (
        f"They Own WHAT?? — Automated Feedback Update\n"
        f"Status:       {status_label}\n"
        f"Reference:    {source} #{int(record_id)} ({report_type}, {jurisdiction.upper() or 'N/A'})\n"
        f"User Email:   {reviewer_email or '(not provided)'} (notified: {'yes' if user_notified else 'no'})\n"
        f"{view_txt}"
        + (f"Admin Dashboard: {dashboard_url}\n" if dashboard_url else "")
        + (f"\nSNAPSHOT DATA: {snapshot_note}\n" if snapshot_note else "")
        + (f"Upstream refresh: {refresh_note}\n" if refresh_note else "")
        + "\nMaintainer Instructions:\n"
        + "\n".join(f"  {i + 1}. {step}" for i, step in enumerate(instr_list))
        + "\n\nAutomated Assessment & Action Taken:\n"
        f"{what_changed}\n"
        f"{rules_txt}"
        f"{revert_txt}\n"
        "Original User Feedback:\n"
        f"{description}\n"
    )

    html_body = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;max-width:660px;line-height:1.5;">
      <div style="padding:12px 16px;border-radius:10px;background:{banner_bg};color:{banner_fg};font-weight:800;font-size:13px;margin-bottom:14px;">
        {html_lib.escape(status_label)}
      </div>
      <table style="border-collapse:collapse;width:100%;font-size:13px;margin-bottom:12px;">
        <tr><td style="padding:4px 10px 4px 0;color:#475569;"><strong>Reference</strong></td><td><code>{html_lib.escape(source)}</code> #{int(record_id)} ({html_lib.escape(str(report_type))}, {html_lib.escape(jurisdiction.upper() or 'N/A')})</td></tr>
        <tr><td style="padding:4px 10px 4px 0;color:#475569;"><strong>User Email</strong></td><td>{html_lib.escape(reviewer_email or '(not provided)')} &middot; User emailed: <strong>{'Yes' if user_notified else 'No'}</strong></td></tr>
        {view_html}
      </table>
      {_dashboard_button_html(dashboard_url)}
      {_snapshot_note_html(snapshot_note)}
      {("<p style='font-size:13px;margin:0 0 14px;'><strong>Upstream refresh:</strong> " + html_lib.escape(refresh_note) + "</p>") if refresh_note else ""}
      <div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:12px 14px;margin-bottom:14px;">
        <div style="font-size:12px;font-weight:800;text-transform:uppercase;color:#1e40af;margin-bottom:6px;">Maintainer Instructions</div>
        <ol style="margin:0;padding-left:18px;font-size:13px;color:#1e3a8a;">
          {''.join(f"<li>{html_lib.escape(step)}</li>" for step in instr_list)}
        </ol>
      </div>
      <h3 style="margin:12px 0 6px;font-size:14px;">Automated Assessment &amp; Action Taken</h3>
      <div style="white-space:pre-wrap;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;font-size:13px;">{html_lib.escape(what_changed)}</div>
      {rules_html}
      {revert_html}
      <h3 style="margin:14px 0 6px;font-size:14px;">Original User Feedback</h3>
      <div style="white-space:pre-wrap;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;font-size:13px;">{html_lib.escape(str(description or ''))}</div>
    </div>
    """
    return subject, text_body, html_body


def send_resolution_maintainer_email(**kwargs) -> bool:
    """Send automated feedback outcome + maintainer instructions to salmunk@gmail.com and salmun@storrsmagic.org."""
    reviewer_email = str(kwargs.get("reviewer_email") or "").strip()
    subject, text_body, html_body = format_resolution_maintainer_email(**kwargs)
    return _smtp_dispatch(
        subject,
        text_body,
        list(MAINTAINER_ESCALATION_RECIPIENTS),
        html_body=html_body,
        reply_to=reviewer_email or None,
    )


def format_human_escalation_email(
    *,
    source: str,
    record_id: int,
    report_type: str,
    jurisdiction: str,
    original_description: str,
    automated_summary: str,
    user_followup_note: str,
    reviewer_email: str = "",
    evidence_url: str = "",
    view_url: str = "",
    revert_url: str = "",
    dashboard_url: Optional[str] = None,
) -> Tuple[str, str, str]:
    """Build high-priority escalation email to salmunk@gmail.com & salmun@storrsmagic.org when a user says it's NOT fixed."""
    if dashboard_url is None:
        dashboard_url = build_admin_dashboard_item_url(source, record_id)
    subject = f"[They Own WHAT?] HUMAN REVIEW REQUESTED — User Says Feedback #{int(record_id)} Still Not Fixed"
    instructions = [
        "Read the user's explanation below describing what is still wrong in their own words.",
        (
            f"Reply directly to this email (Reply-To is set to {reviewer_email}) to let them know once reviewed or fixed."
            if reviewer_email
            else "No user email was attached — fix the underlying issue directly in the codebase/DB."
        ),
    ]
    if revert_url:
        instructions.append("If an automated linking rule caused or worsened this issue, use the 1-click Revert button below.")
    if view_url:
        instructions.append(f"Inspect live page/entity: {view_url}")

    text_body = (
        f"HUMAN REVIEW ESCALATION — Feedback #{int(record_id)} ({source}, {report_type}, {jurisdiction.upper() or 'N/A'})\n"
        f"User Email: {reviewer_email or '(not provided)'}\n"
        + (f"Evidence URL: {evidence_url}\n" if evidence_url else "")
        + (f"Live Link: {view_url}\n" if view_url else "")
        + (f"Admin Dashboard: {dashboard_url}\n" if dashboard_url else "")
        + "\nInstructions for Maintainer:\n"
        + "\n".join(f"  {i + 1}. {s}" for i, s in enumerate(instructions))
        + "\n\n--- USER'S EXPLANATION (WHY IT IS STILL NOT FIXED) ---\n"
        f"{user_followup_note or '(User clicked Not Fixed without adding extra text)'}\n\n"
        "--- WHAT THE AUTOMATED SYSTEM PREVIOUSLY DID / FOUND ---\n"
        f"{automated_summary or '(none recorded)'}\n\n"
        "--- ORIGINAL FEEDBACK SUBMISSION ---\n"
        f"{original_description}\n"
        + (f"\n1-Click Revert Automated Rule: {revert_url}\n" if revert_url else "")
    )

    revert_html = (
        f"<p style='margin:14px 0 0;'><a href='{html_lib.escape(revert_url)}' style='display:inline-block;padding:8px 14px;border-radius:8px;background:#fef2f2;border:1px solid #fecaca;color:#b91c1c;text-decoration:none;font-weight:700;font-size:12px;'>1-Click Revert Automated Rule</a></p>"
        if revert_url
        else ""
    )

    html_body = f"""
    <div style="font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;color:#0f172a;max-width:660px;line-height:1.5;">
      <div style="padding:14px 16px;border-radius:10px;background:#fef2f2;border:1px solid #fecaca;color:#991b1b;margin-bottom:14px;">
        <div style="font-size:11px;font-weight:800;text-transform:uppercase;letter-spacing:0.06em;">Human Review Requested</div>
        <div style="font-size:17px;font-weight:800;margin-top:2px;">User reported Feedback #{int(record_id)} is still not fixed</div>
      </div>
      {_dashboard_button_html(dashboard_url)}
      <div style="background:#eff6ff;border:1px solid #bfdbfe;border-radius:10px;padding:12px 14px;margin-bottom:14px;">
        <div style="font-size:12px;font-weight:800;text-transform:uppercase;color:#1e40af;margin-bottom:6px;">Next Steps for You</div>
        <ol style="margin:0;padding-left:18px;font-size:13px;color:#1e3a8a;">
          {''.join(f"<li>{html_lib.escape(step)}</li>" for step in instructions)}
        </ol>
      </div>
      <h3 style="margin:12px 0 6px;font-size:14px;color:#991b1b;">User&rsquo;s Explanation (In Their Own Words)</h3>
      <div style="white-space:pre-wrap;background:#fff1f2;border:1px solid #fecdd3;border-radius:8px;padding:12px 14px;font-size:14px;">{html_lib.escape(user_followup_note or '(No additional text provided)')}</div>
      {"<p style='font-size:13px;margin:10px 0 0;'><strong>Additional reference URL:</strong> <a href='" + html_lib.escape(evidence_url) + "'>" + html_lib.escape(evidence_url) + "</a></p>" if evidence_url else ""}
      <h3 style="margin:14px 0 6px;font-size:14px;">What the Automated System Previously Checked / Did</h3>
      <div style="white-space:pre-wrap;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;font-size:13px;">{html_lib.escape(automated_summary or '(none recorded)')}</div>
      {revert_html}
      <h3 style="margin:14px 0 6px;font-size:14px;">Original Feedback Submission</h3>
      <div style="white-space:pre-wrap;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px 12px;font-size:13px;">{html_lib.escape(str(original_description or ''))}</div>
    </div>
    """
    return subject, text_body, html_body


def send_human_escalation_email(**kwargs) -> bool:
    """Send human-review escalation email directly to salmunk@gmail.com and salmun@storrsmagic.org."""
    reviewer_email = str(kwargs.get("reviewer_email") or "").strip()
    subject, text_body, html_body = format_human_escalation_email(**kwargs)
    return _smtp_dispatch(
        subject,
        text_body,
        list(MAINTAINER_ESCALATION_RECIPIENTS),
        html_body=html_body,
        reply_to=reviewer_email or None,
    )


def format_general_feedback_email(
    feedback_id: int,
    report_type: str,
    description: str,
    entities: list,
    reviewer_email: str = "",
) -> Tuple[str, str, str]:
    """Build (subject, text_body, html_body) for general /api/feedback submissions."""
    submitted_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    subject = f"[They Own WHAT?] New feedback #{feedback_id}: {report_type}"

    entity_text_lines: List[str] = []
    entity_html_items: List[str] = []
    for e in (entities or []):
        if not isinstance(e, dict):
            val = str(e)
            entity_text_lines.append(f"  - {val}")
            entity_html_items.append(f"<li>{html_lib.escape(val)}</li>")
            continue
        name = e.get("name") or e.get("label") or e.get("title") or "?"
        etype = e.get("type") or "?"
        eid = e.get("id") or e.get("network_key") or e.get("bbl") or "N/A"
        extras = []
        for extra_k in ("jurisdiction", "state", "city", "address", "network_key", "bbl", "context"):
            if e.get(extra_k) and str(e.get(extra_k)) != str(eid):
                extras.append(f"{extra_k}={e.get(extra_k)}")
        extra_str = f" ({', '.join(extras)})" if extras else ""
        line = f"{name} [{etype}] (ID: {eid}){extra_str}"
        entity_text_lines.append(f"  - {line}")
        entity_html_items.append(
            f"<li><strong>{html_lib.escape(str(name))}</strong> [{html_lib.escape(str(etype))}] "
            f"(ID: <code>{html_lib.escape(str(eid))}</code>){html_lib.escape(extra_str)}</li>"
        )

    entities_text_block = (
        "\n\nRelated entities:\n" + "\n".join(entity_text_lines)
        if entity_text_lines
        else "\n\nRelated entities: (none attached)"
    )

    email_txt = f"Reviewer:    {reviewer_email}\n" if reviewer_email else ""
    text_body = (
        "New feedback submitted on They Own WHAT?\n\n"
        f"ID:          #{feedback_id}\n"
        f"Event:       General Feedback (/api/feedback)\n"
        f"Type:        {report_type}\n"
        f"{email_txt}"
        f"Submitted:   {submitted_utc}\n\n"
        f"Description:\n{description}{entities_text_block}\n\n"
        "Automated triage & remediation has been queued; a follow-up update will be sent once evaluated.\n"
        "---\n"
        f"All feedback: {get_public_base_url()}/api/feedback\n"
    )

    entities_html = (
        f"<ul>{''.join(entity_html_items)}</ul>"
        if entity_html_items
        else "<p style='color:#64748b'>(none attached)</p>"
    )
    email_tr = (
        f"<tr><td style='padding: 4px 10px 4px 0; color: #475569;'><strong>Reviewer Email</strong></td><td>{html_lib.escape(reviewer_email)}</td></tr>"
        if reviewer_email
        else ""
    )
    html_body = f"""
    <div style="font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; color: #0f172a; max-width: 680px;">
      <h2 style="margin: 0 0 12px;">New Feedback #{int(feedback_id)}: {html_lib.escape(str(report_type))}</h2>
      <table style="border-collapse: collapse; width: 100%; margin-bottom: 14px; font-size: 14px;">
        <tr><td style="padding: 4px 10px 4px 0; color: #475569;"><strong>Event</strong></td><td>General Feedback (<code>/api/feedback</code>)</td></tr>
        <tr><td style="padding: 4px 10px 4px 0; color: #475569;"><strong>Type</strong></td><td>{html_lib.escape(str(report_type))}</td></tr>
        {email_tr}
        <tr><td style="padding: 4px 10px 4px 0; color: #475569;"><strong>Submitted</strong></td><td>{html_lib.escape(submitted_utc)}</td></tr>
      </table>
      <h3 style="margin: 12px 0 6px; font-size: 15px;">Description</h3>
      <div style="white-space: pre-wrap; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px 12px; font-size: 14px;">{html_lib.escape(str(description or ''))}</div>
      <h3 style="margin: 14px 0 6px; font-size: 15px;">Related Entities</h3>
      {entities_html}
      <p style="margin-top: 16px; font-size: 12px; color: #64748b;">
        Automated assessment &amp; remediation has been queued. View recent submissions:
        <a href="{html_lib.escape(get_public_base_url())}/api/feedback">{html_lib.escape(get_public_base_url())}/api/feedback</a>
      </p>
    </div>
    """
    return subject, text_body, html_body


def _send_email_async(
    feedback_id: int,
    report_type: str,
    description: str,
    entities: list,
    reviewer_email: str = "",
):
    """Fire-and-forget email notification for general feedback submissions."""
    subject, text_body, html_body = format_general_feedback_email(
        feedback_id, report_type, description, entities, reviewer_email=reviewer_email
    )
    send_feedback_notification_email(
        subject, text_body, html_body=html_body, reply_to=reviewer_email or None
    )


def spawn_automated_feedback_processor(feedback_id: Optional[int] = None) -> None:
    """Spawn `updater/process_feedback.py` in the background so incoming reports are assessed
    and fixed promptly without blocking the HTTP response."""
    if str(os.environ.get("DISABLE_AUTO_FEEDBACK_WORKER", "")).strip().lower() in ("1", "true", "yes"):
        return
    repo_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    script_path = os.path.join(repo_root, "updater", "process_feedback.py")
    if not os.path.exists(script_path):
        return
    cmd = [sys.executable, script_path]
    if feedback_id is not None:
        cmd.extend(["--feedback-id", str(int(feedback_id))])
    try:
        subprocess.Popen(
            cmd,
            cwd=repo_root,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    except Exception as exc:
        logger.warning("Failed to spawn automated feedback processor: %s", exc)


# ---------------------------------------------------------------------------
# Models
# ---------------------------------------------------------------------------
class FeedbackSubmit(BaseModel):
    report_type: str = Field(..., description="Type of issue: 'link_request', 'unlink_request', 'data_correction', 'missing_data', 'other'")
    description: str = Field(..., description="User provided details")
    related_entities: List[Dict[str, Any]] = Field(default=[], description="List of related entities (properties, businesses, networks)")
    reviewer_email: str = Field(default="", max_length=200, description="Optional email address for automated outcome and confirmation")
    evidence_url: str = Field(default="", max_length=500, description="Optional public reference URL supporting the request")
    page_url: str = Field(default="", max_length=500, description="Page URL where the user clicked Feedback")
    jurisdiction: str = Field(default="", max_length=40, description="Active state/jurisdiction context")
    website: str = Field(default="", max_length=200, description="Anti-spam honeypot (must stay blank)")


class FollowupSubmit(BaseModel):
    source: str = Field(..., description="'general' or 'review'")
    id: int = Field(..., ge=1)
    choice: str = Field(..., description="'fixed' or 'not_fixed'")
    token: str = Field(..., min_length=10)
    explanation: str = Field(default="", max_length=4000)
    evidence_url: str = Field(default="", max_length=500)


def _check_feedback_rate_limit(request: Optional[Request]) -> None:
    if request is None:
        return
    ip = (
        request.headers.get("cf-connecting-ip")
        or (request.headers.get("x-forwarded-for") or "").split(",", 1)[0].strip()
        or (request.client.host if request.client else "127.0.0.1")
    )
    key = hashlib.sha256(f"fb-rl:{ip}".encode("utf-8")).hexdigest()[:20]
    now = time.time()
    q = _FEEDBACK_RATE_BUCKETS[key]
    while q and now - q[0] > _FEEDBACK_RATE_WINDOW_SEC:
        q.popleft()
    if len(q) >= _FEEDBACK_RATE_MAX_PER_HOUR:
        raise HTTPException(
            status_code=429,
            detail="Too many feedback requests submitted recently. Please wait a bit before submitting another.",
        )
    q.append(now)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
@router.post("/api/feedback")
def submit_feedback(feedback: FeedbackSubmit, request: Request, conn=Depends(get_db_connection)):
    """
    Submit user feedback about data quality issues.
    Queues automated assessment/remediation, sends optional user acknowledgment,
    and notifies maintainers once assessed.
    """
    # Silent honeypot trap for automated spam bots
    if (feedback.website or "").strip():
        return {
            "id": 0,
            "status": "submitted",
            "auto_reply_sent": False,
            "message": FEEDBACK_AUTO_REPLY_MESSAGE,
        }

    _check_feedback_rate_limit(request)

    raw_email = (feedback.reviewer_email or "").strip()
    if raw_email and not extract_valid_email(raw_email, allow_internal=True):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    reviewer_email = extract_valid_email(raw_email, feedback.description)

    clean_desc = (feedback.description or "").strip()
    if not clean_desc:
        raise HTTPException(status_code=400, detail="Please include a short description of your feedback.")

    clean_evidence_url = (feedback.evidence_url or "").strip()
    if clean_evidence_url and not re.match(r"^https?://", clean_evidence_url, re.IGNORECASE):
        raise HTTPException(status_code=400, detail="Reference URL must start with http:// or https://.")

    clean_page_url = (feedback.page_url or "").strip()[:500]
    clean_jur = (feedback.jurisdiction or "").strip().upper()[:40]
    if not clean_jur:
        for ent in (feedback.related_entities or []):
            if isinstance(ent, dict) and (ent.get("jurisdiction") or ent.get("state")):
                clean_jur = str(ent.get("jurisdiction") or ent.get("state")).strip().upper()[:40]
                break

    try:
        ensure_user_feedback_columns(conn)
        entities_json = json.dumps(feedback.related_entities or [])
        with conn.cursor() as cursor:
            # 15-minute duplicate guard to avoid accidental double-submits
            cursor.execute(
                """
                SELECT id FROM user_feedback
                WHERE report_type = %s
                  AND description = %s
                  AND COALESCE(related_entities::text, '[]') = %s
                  AND created_at > NOW() - INTERVAL '15 minutes'
                ORDER BY id DESC
                LIMIT 1
                """,
                (feedback.report_type, clean_desc, entities_json),
            )
            dup = cursor.fetchone()
            if dup:
                return {
                    "id": int(dup[0]),
                    "status": "submitted",
                    "deduplicated": True,
                    "auto_reply_sent": False,
                    "message": FEEDBACK_AUTO_REPLY_MESSAGE,
                }

            cursor.execute(
                """
                INSERT INTO user_feedback (
                    report_type, description, related_entities, reviewer_email,
                    evidence_url, page_url, jurisdiction, assessment_status,
                    auto_reply_sent_at, created_at
                )
                VALUES (
                    %s, %s, %s, %s,
                    %s, %s, %s, 'pending',
                    CASE WHEN %s <> '' THEN NOW() ELSE NULL END, NOW()
                )
                RETURNING id
                """,
                (
                    feedback.report_type,
                    clean_desc,
                    entities_json,
                    reviewer_email,
                    clean_evidence_url,
                    clean_page_url,
                    clean_jur,
                    reviewer_email,
                ),
            )
            conn.commit()
            new_id = int(cursor.fetchone()[0])

        # Fire immediate receipt auto-reply to the user if they provided an email address
        if reviewer_email:
            spawn_reviewer_auto_reply_email(
                reviewer_email,
                reference_id=new_id,
                event_label=f"Feedback ({feedback.report_type})",
                summary=clean_desc,
            )

        # Trigger immediate background automated assessment + fix + outcome emails
        # (Maintainers receive the assessed outcome email with instructions — no duplicate raw spam!)
        spawn_automated_feedback_processor(feedback_id=new_id)

        return {
            "id": new_id,
            "status": "submitted",
            "auto_reply_sent": bool(reviewer_email),
            "message": FEEDBACK_AUTO_REPLY_MESSAGE,
        }
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/feedback")
def get_feedback(limit: int = 50, conn=Depends(get_db_connection)):
    """Get list of recent user feedback reports with automated assessment & follow-up status."""
    try:
        ensure_user_feedback_columns(conn)
        with conn.cursor(cursor_factory=RealDictCursor) as cursor:
            cursor.execute(
                """
                SELECT id, report_type, description, related_entities, status,
                       jurisdiction, assessment_status, assessment_summary,
                       user_followup_status, user_followup_note, created_at, assessed_at
                FROM user_feedback
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (limit,),
            )
            return cursor.fetchall()
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


# ---------------------------------------------------------------------------
# Prefetch-Safe User Follow-Up Page (Confirm Fixed vs Explain for Human Review)
# ---------------------------------------------------------------------------
FOLLOWUP_PAGE_JS = r"""
(function () {
  const form = document.getElementById('followup-form');
  const noteGroup = document.getElementById('not-fixed-fields');
  const noteInput = document.getElementById('followup-explanation');
  const urlInput = document.getElementById('followup-url');
  const submitBtn = document.getElementById('followup-submit-btn');
  const statusBox = document.getElementById('followup-status');
  if (!form || !statusBox) return;

  function selectedChoice() {
    const checked = form.querySelector('input[name="choice"]:checked');
    return checked ? checked.value : 'fixed';
  }

  function syncVisibility() {
    const isNotFixed = selectedChoice() === 'not_fixed';
    if (noteGroup) noteGroup.hidden = !isNotFixed;
    if (noteInput) noteInput.required = isNotFixed;
    if (submitBtn) {
      submitBtn.textContent = isNotFixed
        ? 'Send to Human Reviewer'
        : 'Confirm Issue Is Fixed';
      submitBtn.className = isNotFixed ? 'btn btn-escalate' : 'btn btn-confirm';
    }
  }

  form.querySelectorAll('input[name="choice"]').forEach(function (radio) {
    radio.addEventListener('change', syncVisibility);
  });
  syncVisibility();

  function setStatus(kind, msg) {
    statusBox.className = 'status-box ' + kind;
    statusBox.textContent = msg;
    statusBox.hidden = false;
  }

  form.addEventListener('submit', async function (event) {
    event.preventDefault();
    const choice = selectedChoice();
    const explanation = (noteInput && noteInput.value || '').trim();
    const evidenceUrl = (urlInput && urlInput.value || '').trim();

    if (choice === 'not_fixed' && explanation.length < 5) {
      setStatus('err', 'Please explain briefly in your own words what is still wrong so a human reviewer can help.');
      if (noteInput) noteInput.focus();
      return;
    }

    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = choice === 'not_fixed' ? 'Sending to human reviewer…' : 'Confirming…';
    }
    try {
      const res = await fetch('/api/feedback/followup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          source: form.dataset.source || 'general',
          id: Number(form.dataset.id || 0),
          choice: choice,
          token: form.dataset.token || '',
          explanation: explanation,
          evidence_url: evidenceUrl,
        }),
      });
      const data = await res.json().catch(function () { return {}; });
      if (!res.ok) {
        throw new Error(data.detail || ('HTTP ' + res.status));
      }
      setStatus('ok', data.message || 'Thank you — your response has been saved.');
      if (submitBtn) {
        submitBtn.textContent = choice === 'not_fixed' ? 'Sent for Human Review' : 'Confirmed Fixed';
      }
      if (noteInput) noteInput.disabled = true;
      if (urlInput) urlInput.disabled = true;
      form.querySelectorAll('input[name="choice"]').forEach(function (r) { r.disabled = true; });
    } catch (err) {
      setStatus('err', 'Could not submit response: ' + (err && err.message ? err.message : String(err)));
      if (submitBtn) {
        submitBtn.disabled = false;
        syncVisibility();
      }
    }
  });
})();
""".strip()


@router.get("/api/feedback/followup.js")
def serve_followup_js():
    return Response(
        content=FOLLOWUP_PAGE_JS,
        media_type="application/javascript; charset=utf-8",
        headers={"Cache-Control": "no-store", "Content-Security-Policy": CSP_HEADER},
    )


def _fetch_followup_record(conn, source: str, record_id: int) -> Optional[Dict[str, Any]]:
    clean_source = "review" if str(source).strip().lower() == "review" else "general"
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        if clean_source == "review":
            ensure_review_report_followup_columns(conn)
            cur.execute("SELECT * FROM network_error_reports WHERE id = %s", (int(record_id),))
            row = cur.fetchone()
            if not row:
                return None
            eval_sum = row.get("evaluation_summary") if isinstance(row.get("evaluation_summary"), dict) else {}
            return {
                "source": "review",
                "id": int(row["id"]),
                "report_type": str(row.get("report_kind") or "false_positive"),
                "jurisdiction": str(row.get("jurisdiction") or ""),
                "description": str(row.get("explanation") or f"{row.get('target_type')}: {row.get('target_value')}"),
                "automated_summary": str(eval_sum.get("rationale") or ""),
                "reviewer_email": str(row.get("reviewer_email") or ""),
                "page_url": (f"{get_public_base_url()}{row.get('source_path')}" if row.get("source_path") else ""),
                "user_followup_status": str(row.get("user_followup_status") or ""),
                "user_followup_note": str(row.get("user_followup_note") or ""),
                "linked_review_report_id": int(row["id"]),
                "applied_rules": row.get("applied_rules") if isinstance(row.get("applied_rules"), list) else [],
            }
        else:
            ensure_user_feedback_columns(conn)
            cur.execute("SELECT * FROM user_feedback WHERE id = %s", (int(record_id),))
            row = cur.fetchone()
            if not row:
                return None
            asum = row.get("assessment_summary") if isinstance(row.get("assessment_summary"), dict) else {}
            return {
                "source": "general",
                "id": int(row["id"]),
                "report_type": str(row.get("report_type") or "other"),
                "jurisdiction": str(row.get("jurisdiction") or ""),
                "description": str(row.get("description") or ""),
                "automated_summary": str(asum.get("user_message") or asum.get("rationale") or ""),
                "reviewer_email": str(row.get("reviewer_email") or ""),
                "page_url": str(row.get("page_url") or ""),
                "user_followup_status": str(row.get("user_followup_status") or ""),
                "user_followup_note": str(row.get("user_followup_note") or ""),
                "linked_review_report_id": row.get("linked_review_report_id"),
                "applied_rules": asum.get("applied_rules") if isinstance(asum.get("applied_rules"), list) else [],
            }


@router.get("/api/feedback/followup", response_class=HTMLResponse)
def get_feedback_followup_page(
    source: str = Query("general"),
    id: int = Query(..., ge=1),
    choice: str = Query("fixed"),
    token: str = Query(""),
    conn=Depends(get_db_connection),
):
    """Prefetch-safe GET page letting users confirm their issue is fixed or explain in their own words
    what is still wrong (triggering human review). Zero state mutation happens on GET."""
    clean_source = "review" if str(source).strip().lower() == "review" else "general"
    clean_choice = "not_fixed" if str(choice).strip().lower() == "not_fixed" else "fixed"
    expected_key = f"feedback-followup:{clean_source}:{int(id)}"
    ok, _payload, err = verify_review_token(token, expected_item_key=expected_key)
    if not ok:
        return HTMLResponse(
            content=f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex,nofollow">
            <title>Feedback Link Expired — They Own WHAT??</title></head>
            <body style="font-family:system-ui,sans-serif;padding:2rem;background:#f8fafc;color:#0f172a;">
            <main style="max-width:560px;margin:auto;background:#ffffff;padding:1.5rem;border-radius:14px;border:1px solid #e2e8f0;">
            <h1 style="margin-top:0;font-size:1.25rem;">Feedback Follow-Up Link Invalid or Expired</h1>
            <p style="color:#be123c;">{html_lib.escape(err)}</p>
            <p style="font-size:0.9rem;color:#475569;">You can submit a fresh note anytime at <a href="{html_lib.escape(get_public_base_url())}">{html_lib.escape(get_public_base_url())}</a>.</p>
            </main></body></html>""",
            status_code=403,
            headers={"Content-Security-Policy": CSP_HEADER, "X-Robots-Tag": "noindex, nofollow"},
        )

    rec = _fetch_followup_record(conn, clean_source, int(id))
    if not rec:
        raise HTTPException(status_code=404, detail=f"Feedback #{id} not found.")

    already = rec.get("user_followup_status") or ""
    already_banner = ""
    if already == "confirmed_fixed":
        already_banner = "<div class='status-box ok'>You already confirmed this issue looks fixed. You can still update your response below if something changed.</div>"
    elif already == "not_fixed":
        already_banner = "<div class='status-box warn'>This request was already escalated for human review. You can submit an updated note below if needed.</div>"

    fixed_checked = " checked" if clean_choice == "fixed" else ""
    not_fixed_checked = " checked" if clean_choice == "not_fixed" else ""
    note_hidden = "" if clean_choice == "not_fixed" else " hidden"

    page_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="robots" content="noindex, nofollow">
  <title>Feedback #{int(id)} Follow-Up — They Own WHAT??</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 0; padding: 1.25rem; background: #f8fafc; color: #0f172a; line-height: 1.5; }}
    main {{ max-width: 620px; margin: 1.5rem auto; background: #fff; border: 1px solid #e2e8f0; border-radius: 16px; padding: 1.5rem; box-shadow: 0 10px 25px -10px rgb(15 23 42 / 0.12); }}
    h1 {{ margin: 0 0 0.35rem; font-size: 1.35rem; }}
    .sub {{ color: #475569; font-size: 0.9rem; margin: 0 0 1.25rem; }}
    .card {{ background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 0.85rem 1rem; margin-bottom: 1rem; font-size: 0.88rem; }}
    .card-label {{ font-size: 0.72rem; font-weight: 800; text-transform: uppercase; letter-spacing: 0.06em; color: #64748b; margin-bottom: 0.25rem; }}
    fieldset {{ border: 1px solid #cbd5e1; border-radius: 12px; padding: 0.85rem 1rem; margin: 0 0 1rem; }}
    legend {{ font-size: 0.8rem; font-weight: 800; color: #334155; padding: 0 0.35rem; }}
    .radio-opt {{ display: flex; align-items: flex-start; gap: 0.6rem; padding: 0.55rem 0.6rem; border-radius: 8px; cursor: pointer; font-size: 0.95rem; font-weight: 600; }}
    .radio-opt:hover {{ background: #f1f5f9; }}
    .radio-opt input {{ margin-top: 0.25rem; width: 1.1rem; height: 1.1rem; accent-color: #0f172a; }}
    label.field-label {{ display: block; font-size: 0.85rem; font-weight: 700; color: #1e293b; margin-bottom: 0.3rem; }}
    .hint {{ display: block; font-size: 0.78rem; color: #64748b; margin-bottom: 0.45rem; }}
    textarea, input[type="url"] {{ width: 100%; font: inherit; font-size: 1rem; padding: 0.7rem 0.85rem; border: 1px solid #94a3b8; border-radius: 10px; background: #fff; color: #0f172a; }}
    textarea {{ min-height: 120px; resize: vertical; }}
    .field-group {{ margin-bottom: 1rem; }}
    .btn {{ display: inline-flex; align-items: center; justify-content: center; min-height: 46px; padding: 0.65rem 1.25rem; border: 0; border-radius: 10px; font: inherit; font-weight: 700; font-size: 0.95rem; color: #fff; cursor: pointer; }}
    .btn-confirm {{ background: #059669; }}
    .btn-confirm:hover {{ background: #047857; }}
    .btn-escalate {{ background: #e11d48; }}
    .btn-escalate:hover {{ background: #be123c; }}
    .btn:disabled {{ opacity: 0.6; cursor: not-allowed; }}
    .status-box {{ margin-bottom: 1rem; padding: 0.85rem 1rem; border-radius: 10px; font-size: 0.9rem; font-weight: 600; }}
    .status-box.ok {{ background: #ecfdf5; border: 1px solid #a7f3d0; color: #065f46; }}
    .status-box.warn {{ background: #fffbeb; border: 1px solid #fde68a; color: #92400e; }}
    .status-box.err {{ background: #fef2f2; border: 1px solid #fecaca; color: #991b1b; }}
    .footer {{ margin-top: 1.25rem; font-size: 0.8rem; color: #64748b; }}
  </style>
</head>
<body>
  <main>
    <h1>Feedback #{int(id)} — Is this fixed?</h1>
    <p class="sub">Let us know whether our automated update resolved your request, or explain what&rsquo;s still wrong so a human reviewer can follow up.</p>
    {already_banner}
    <div id="followup-status" class="status-box" role="status" aria-live="polite" hidden></div>

    <div class="card">
      <div class="card-label">What our automated system did</div>
      <div style="white-space:pre-wrap;">{html_lib.escape(rec['automated_summary'] or 'Automated review completed.')}</div>
    </div>
    <div class="card">
      <div class="card-label">Your original request</div>
      <div style="white-space:pre-wrap;">{html_lib.escape(rec['description'])}</div>
    </div>

    <form id="followup-form" action="/api/feedback/followup" method="POST"
          data-source="{html_lib.escape(clean_source)}"
          data-id="{int(id)}"
          data-token="{html_lib.escape(token)}">
      <fieldset>
        <legend>Do you think this is fixed now?</legend>
        <label class="radio-opt">
          <input type="radio" name="choice" value="fixed"{fixed_checked}>
          <span>Yes, this looks fixed</span>
        </label>
        <label class="radio-opt">
          <input type="radio" name="choice" value="not_fixed"{not_fixed_checked}>
          <span>No, still not fixed &mdash; escalate to a human reviewer</span>
        </label>
      </fieldset>

      <div id="not-fixed-fields"{note_hidden}>
        <div class="field-group">
          <label class="field-label" for="followup-explanation">What is still wrong? (in your own words)</label>
          <span class="hint">Include any helpful property addresses, LLC names, or context. Your request will be reviewed by a human and we&rsquo;ll get back to you.</span>
          <textarea id="followup-explanation" name="explanation" maxlength="4000" placeholder="Explain what still looks wrong or what changed unexpectedly...">{html_lib.escape(rec.get('user_followup_note') or '')}</textarea>
        </div>
        <div class="field-group">
          <label class="field-label" for="followup-url">Optional public reference URL</label>
          <span class="hint">Format: https://example.com/...</span>
          <input id="followup-url" name="evidence_url" type="url" autocorrect="off" autocapitalize="none" spellcheck="false" maxlength="500" placeholder="https://...">
        </div>
      </div>

      <button id="followup-submit-btn" type="submit" class="btn {'btn-escalate' if clean_choice == 'not_fixed' else 'btn-confirm'}">
        {'Send to Human Reviewer' if clean_choice == 'not_fixed' else 'Confirm Issue Is Fixed'}
      </button>
    </form>

    <p class="footer"><a href="{html_lib.escape(get_public_base_url())}">Return to They Own WHAT??</a></p>
  </main>
  <script src="/api/feedback/followup.js" defer></script>
</body>
</html>"""
    return HTMLResponse(
        content=page_html,
        headers={"Content-Security-Policy": CSP_HEADER, "X-Robots-Tag": "noindex, nofollow"},
    )


@router.post("/api/feedback/followup")
def post_feedback_followup(payload: FollowupSubmit, conn=Depends(get_db_connection)):
    """Record the user's confirmation ('fixed') or human-review escalation ('not_fixed')."""
    clean_source = "review" if str(payload.source).strip().lower() == "review" else "general"
    clean_choice = "not_fixed" if str(payload.choice).strip().lower() == "not_fixed" else "fixed"
    expected_key = f"feedback-followup:{clean_source}:{int(payload.id)}"
    ok, _tok_payload, err = verify_review_token(payload.token, expected_item_key=expected_key)
    if not ok:
        raise HTTPException(status_code=403, detail=err)

    rec = _fetch_followup_record(conn, clean_source, int(payload.id))
    if not rec:
        raise HTTPException(status_code=404, detail=f"Feedback #{payload.id} not found.")

    clean_note = (payload.explanation or "").strip()
    clean_url = (payload.evidence_url or "").strip()
    if clean_choice == "not_fixed" and len(clean_note) < 5:
        raise HTTPException(
            status_code=400,
            detail="Please explain in your own words what is still wrong so a human reviewer can help.",
        )
    if clean_url and not re.match(r"^https?://", clean_url, re.IGNORECASE):
        raise HTTPException(status_code=400, detail="Reference URL must start with http:// or https://.")

    followup_status = "confirmed_fixed" if clean_choice == "fixed" else "not_fixed"

    with conn.cursor() as cur:
        if clean_source == "review":
            ensure_review_report_followup_columns(conn)
            cur.execute(
                """
                UPDATE network_error_reports
                SET user_followup_status = %s,
                    user_followup_note = %s,
                    user_followup_at = NOW(),
                    status = CASE WHEN %s = 'not_fixed' THEN 'needs_human_review' ELSE status END,
                    updated_at = NOW()
                WHERE id = %s
                """,
                (followup_status, clean_note, followup_status, int(payload.id)),
            )
        else:
            ensure_user_feedback_columns(conn)
            cur.execute(
                """
                UPDATE user_feedback
                SET user_followup_status = %s,
                    user_followup_note = %s,
                    user_followup_at = NOW(),
                    status = CASE WHEN %s = 'confirmed_fixed' THEN 'resolved' ELSE 'human_review_requested' END,
                    resolved_at = CASE WHEN %s = 'confirmed_fixed' THEN NOW() ELSE resolved_at END
                WHERE id = %s
                """,
                (followup_status, clean_note, followup_status, followup_status, int(payload.id)),
            )
    conn.commit()

    if clean_choice == "not_fixed":
        revert_url = ""
        linked_rep_id = rec.get("linked_review_report_id")
        if linked_rep_id and rec.get("applied_rules"):
            rev_token = sign_review_token(
                f"review-report:{int(linked_rep_id)}",
                reviewer="salmunk@gmail.com",
                ttl_days=30,
            )
            revert_url = (
                f"{get_public_base_url()}/api/review-reports/revert?"
                + urlencode({"report_id": int(linked_rep_id), "token": rev_token})
            )

        threading.Thread(
            target=send_human_escalation_email,
            kwargs={
                "source": clean_source,
                "record_id": int(payload.id),
                "report_type": rec["report_type"],
                "jurisdiction": rec["jurisdiction"],
                "original_description": rec["description"],
                "automated_summary": rec["automated_summary"],
                "user_followup_note": clean_note,
                "reviewer_email": rec["reviewer_email"],
                "evidence_url": clean_url,
                "view_url": rec["page_url"],
                "revert_url": revert_url,
            },
            daemon=True,
        ).start()

        return {
            "ok": True,
            "followup_status": followup_status,
            "escalated_to_human": True,
            "message": (
                "Thank you for explaining what's still wrong. Your request has been sent for human review "
                "and we'll get back to you."
            ),
        }

    return {
        "ok": True,
        "followup_status": followup_status,
        "escalated_to_human": False,
        "message": "Thanks for confirming! We're glad the automated update resolved your issue.",
    }
