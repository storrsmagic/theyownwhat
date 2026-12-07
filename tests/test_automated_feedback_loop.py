#!/usr/bin/env python3
"""
tests/test_automated_feedback_loop.py
=====================================
End-to-end verification of the upgraded automated feedback loop:
  1. Confirmation copy & receipt auto-reply
  2. Automated assessment (insufficient info vs actionable feedback vs spam honeypot)
  3. Resolution emails to BOTH user (with HMAC-signed Fixed / Not Fixed buttons)
     and maintainers (salmunk@gmail.com + salmun@storrsmagic.org with instructions)
  4. Prefetch-safe GET /api/feedback/followup + POST /api/feedback/followup:
     - Confirming 'fixed' resolves the report quietly
     - Selecting 'not_fixed' with user's own words escalates to salmunk@gmail.com
       and salmun@storrsmagic.org with full instructions & Reply-To
"""

from __future__ import annotations

import os
import sys
import unittest
from unittest.mock import MagicMock, patch

import psycopg2
from psycopg2.extras import RealDictCursor
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from api.feedback import (
    FEEDBACK_AUTO_REPLY_MESSAGE,
    MAINTAINER_ESCALATION_RECIPIENTS,
    build_feedback_followup_url,
    format_human_escalation_email,
    format_resolution_maintainer_email,
    format_resolution_user_email,
)
from api.main import app
from updater.process_feedback import _deterministic_assess, _process_single_user_feedback


def _db_url() -> str:
    raw = os.environ.get("DATABASE_URL") or "postgresql://user:password@localhost:5432/ctdata"
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


class TestAutomatedFeedbackLoop(unittest.TestCase):
    def setUp(self):
        self.conn = psycopg2.connect(_db_url())
        self.created_ids = []

    def tearDown(self):
        if self.created_ids:
            with self.conn.cursor() as cur:
                cur.execute("DELETE FROM user_feedback WHERE id = ANY(%s)", (self.created_ids,))
            self.conn.commit()
        self.conn.close()

    def test_confirmation_message_mentions_automated_system_and_optional_email(self):
        msg_l = FEEDBACK_AUTO_REPLY_MESSAGE.lower()
        self.assertIn("automated system", msg_l)
        self.assertIn("optional", msg_l)
        self.assertIn("fixed or not", msg_l)

    def test_maintainer_recipients_include_both_required_addresses(self):
        self.assertIn("salmunk@gmail.com", MAINTAINER_ESCALATION_RECIPIENTS)
        self.assertIn("salmun@storrsmagic.org", MAINTAINER_ESCALATION_RECIPIENTS)

    def test_resolution_user_email_contains_both_signed_followup_buttons(self):
        subj, txt, html = format_resolution_user_email(
            source="general",
            record_id=9001,
            outcome_status="auto_fixed",
            what_changed="Applied third_party_hub_block for shared UPS store address.",
            original_summary="Unrelated landlords linked via UPS Store",
            reviewer_email="advocate@tenantunion.org",
            view_url="https://theyownwhat.net/ma",
        )
        self.assertIn("#9001", subj)
        self.assertIn("choice=fixed", txt)
        self.assertIn("choice=not_fixed", txt)
        self.assertIn("/api/feedback/followup?", html)
        self.assertIn("Yes, it looks fixed", html)
        self.assertIn("No, still not fixed", html)

    def test_maintainer_and_escalation_emails_include_instructions(self):
        subj, txt, html = format_resolution_maintainer_email(
            source="general",
            record_id=9002,
            outcome_status="auto_fixed",
            report_type="unlink_request",
            jurisdiction="ma",
            description="Shared UPS Store address merged two landlords.",
            what_changed="Added global third_party_hub_block and rebuilt MA.",
            reviewer_email="advocate@tenantunion.org",
            user_notified=True,
            applied_rules=[{"rule_type": "third_party_hub_block", "rule_key": "123 MAIN ST", "scope": "global"}],
            revert_url="https://theyownwhat.net/api/review-reports/revert?report_id=55&token=abc",
        )
        self.assertIn("Auto-Fixed", subj)
        self.assertIn("Maintainer Instructions", html)
        self.assertIn("1-Click Revert", html)
        self.assertIn("third_party_hub_block", txt)

        esubj, etxt, ehtml = format_human_escalation_email(
            source="general",
            record_id=9002,
            report_type="unlink_request",
            jurisdiction="ma",
            original_description="Shared UPS Store address merged two landlords.",
            automated_summary="Added global rule.",
            user_followup_note="One more LLC at Suite 400 is still mixed into the same network.",
            reviewer_email="advocate@tenantunion.org",
            view_url="https://theyownwhat.net/ma",
        )
        self.assertIn("HUMAN REVIEW REQUESTED", esubj)
        self.assertIn("Suite 400", etxt)
        self.assertIn("Next Steps for You", ehtml)

    def test_deterministic_assessment_detects_insufficient_info_and_spam(self):
        insuff = _deterministic_assess(
            {"report_type": "link_request", "description": "please fix", "related_entities": []}
        )
        self.assertFalse(insuff["has_enough_info"])
        self.assertTrue(len(insuff["missing_details"]) >= 1)

        spam = _deterministic_assess(
            {"report_type": "other", "description": "Buy followers and crypto signals on telegram @scam", "related_entities": []}
        )
        self.assertEqual(spam["category"], "spam")

    def test_full_submit_assess_and_followup_escalation_flow(self):
        with (
            patch("api.feedback.spawn_automated_feedback_processor") as mock_worker,
            patch("api.feedback.spawn_reviewer_auto_reply_email") as mock_ack,
            patch("updater.process_feedback.send_resolution_user_email", return_value=True) as mock_user_email,
            patch("updater.process_feedback.send_resolution_maintainer_email", return_value=True) as mock_admin_email,
            patch("api.feedback.send_human_escalation_email", return_value=True) as mock_escalate,
            patch.dict(os.environ, {"DISABLE_FEEDBACK_AI": "1"}),
        ):
            with TestClient(app) as client:
                # 1. Honeypot spam silently rejected without DB insert
                hp_res = client.post(
                    "/api/feedback",
                    json={"report_type": "other", "description": "spam bot", "website": "http://spam.example"},
                )
                self.assertEqual(hp_res.status_code, 200)
                self.assertEqual(hp_res.json()["id"], 0)
                self.assertEqual(mock_worker.call_count, 0)

                # 2. Real submission with insufficient info
                sub_res = client.post(
                    "/api/feedback",
                    json={
                        "report_type": "link_request",
                        "description": "link these please",
                        "related_entities": [],
                        "reviewer_email": "tenant.advocate@example.org",
                        "page_url": "https://theyownwhat.net/ct",
                    },
                )
                self.assertEqual(sub_res.status_code, 200, sub_res.text)
                sub_data = sub_res.json()
                fb_id = int(sub_data["id"])
                self.created_ids.append(fb_id)
                self.assertEqual(sub_data["message"], FEEDBACK_AUTO_REPLY_MESSAGE)
                self.assertTrue(sub_data["auto_reply_sent"])
                mock_worker.assert_called_once_with(feedback_id=fb_id)
                mock_ack.assert_called_once()

                # 3. Run automated assessment on that DB row
                with self.conn.cursor(cursor_factory=RealDictCursor) as cur:
                    cur.execute("SELECT * FROM user_feedback WHERE id = %s", (fb_id,))
                    row = dict(cur.fetchone())
                out = _process_single_user_feedback(self.conn, row, skip_rebuild=True)
                self.assertEqual(out["status"], "insufficient_info")
                self.assertTrue(out["emailed_user"])
                self.assertTrue(out["emailed_admin"])
                mock_user_email.assert_called_once()
                mock_admin_email.assert_called_once()

                # 4. Prefetch-safe GET /api/feedback/followup must NOT mutate DB state
                url_not_fixed = build_feedback_followup_url(
                    "general", fb_id, choice="not_fixed", reviewer_email="tenant.advocate@example.org", base_url=""
                )
                get_res = client.get(url_not_fixed)
                self.assertEqual(get_res.status_code, 200)
                self.assertIn("What is still wrong?", get_res.text)
                with self.conn.cursor() as cur:
                    cur.execute("SELECT user_followup_status FROM user_feedback WHERE id = %s", (fb_id,))
                    self.assertEqual(cur.fetchone()[0], "")

                # Extract token from URL
                token = url_not_fixed.split("token=")[1]

                # 5. POST 'not_fixed' with user's explanation -> escalates to human reviewers
                post_nf = client.post(
                    "/api/feedback/followup",
                    json={
                        "source": "general",
                        "id": fb_id,
                        "choice": "not_fixed",
                        "token": token,
                        "explanation": "123 Maple St LLC and 125 Maple St LLC in Hartford share the same manager.",
                    },
                )
                self.assertEqual(post_nf.status_code, 200, post_nf.text)
                self.assertTrue(post_nf.json()["escalated_to_human"])
                self.assertIn("human review", post_nf.json()["message"].lower())

                # Give daemon thread a brief moment to invoke mocked escalation email
                import time
                time.sleep(0.15)
                mock_escalate.assert_called_once()
                esc_kwargs = mock_escalate.call_args.kwargs
                self.assertEqual(esc_kwargs["reviewer_email"], "tenant.advocate@example.org")
                self.assertIn("123 Maple St LLC", esc_kwargs["user_followup_note"])

                # 6. POST 'fixed' -> confirms resolved cleanly without escalating
                post_ok = client.post(
                    "/api/feedback/followup",
                    json={
                        "source": "general",
                        "id": fb_id,
                        "choice": "fixed",
                        "token": token,
                    },
                )
                self.assertEqual(post_ok.status_code, 200, post_ok.text)
                self.assertFalse(post_ok.json()["escalated_to_human"])
                with self.conn.cursor() as cur:
                    cur.execute("SELECT status, user_followup_status FROM user_feedback WHERE id = %s", (fb_id,))
                    st, fu = cur.fetchone()
                    self.assertEqual(st, "resolved")
                    self.assertEqual(fu, "confirmed_fixed")


if __name__ == "__main__":
    unittest.main()
