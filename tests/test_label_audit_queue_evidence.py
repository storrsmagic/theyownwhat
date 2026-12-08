import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from api.main import app
from api.audit_review_routes import sign_review_token
from updater.post_rebuild_label_audit import (
    clean_primary_evidence_urls,
    detect_candidate_cautions,
    format_evidence_url_label,
    is_noop_label_change,
)


class TestLabelAuditEvidenceAndBatch(unittest.TestCase):
    def test_is_noop_label_change(self):
        self.assertTrue(
            is_noop_label_change(
                "ANTHONY J NERI PROPERTY RENTALS LLC",
                None,
                "Anthony J Neri Property Rentals LLC",
            )
        )
        self.assertTrue(
            is_noop_label_change("Ares Commercial Properties", None, "Ares Commercial Properties")
        )
        self.assertTrue(
            is_noop_label_change("Sodexo America LLC", None, "Sodexo")
        )
        self.assertTrue(
            is_noop_label_change("Wai John E 1981 Lvg Trust", None, "John E. Wai 1981 Living Trust")
        )
        self.assertFalse(
            is_noop_label_change("VILLA HOUSING FOUNDATION", None, "Momentum")
        )
        self.assertFalse(
            is_noop_label_change("GARDENS OWNER LLC", None, "Blackstone Real Estate Income Trust (BREIT)")
        )
        self.assertFalse(
            is_noop_label_change("WASHINGTON TERMINAL COMPANY", None, "Amtrak")
        )

    def test_clean_primary_evidence_urls(self):
        raw = [
            "https://www.google.com/search?q=%22Menachem+Gurevitch%22",
            "https://www.mandymanagement.com/about",
            "https://www.mandymanagement.com/about",
            "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFzUkNz",
        ]
        cleaned = clean_primary_evidence_urls(raw)
        self.assertEqual(
            cleaned,
            [
                "https://www.mandymanagement.com/about",
                "https://vertexaisearch.cloud.google.com/grounding-api-redirect/AUZIYQFzUkNz",
            ],
        )
        self.assertEqual(format_evidence_url_label(cleaned[0], 1), "mandymanagement.com/about")
        self.assertIn("Google Search Grounded Source #2", format_evidence_url_label(cleaned[1], 2))

    def test_detect_candidate_cautions_flags_brokerages_and_3p_managers(self):
        broker_cand = {
            "jurisdiction": "ny",
            "current_display_name": "LINDA LIGHT",
            "suggested_operator_name": "Coldwell Banker Realty",
            "rationale": "Linda Light is an Associate Broker based in Marina Del Rey.",
            "evidence_snippets": ["Linda Light is an Associate Broker."],
        }
        cautions = detect_candidate_cautions(broker_cand)
        self.assertTrue(any("Brokerage caution" in c for c in cautions), cautions)

        pm_cand = {
            "jurisdiction": "ny",
            "current_display_name": "VICTOR M / ANA M AVILA",
            "suggested_operator_name": "Properties West Management Company",
            "rationale": "Mailing address matches regional property management operator.",
            "evidence_snippets": [],
        }
        pm_cautions = detect_candidate_cautions(pm_cand)
        self.assertTrue(any("3rd-party manager caution" in c for c in pm_cautions), pm_cautions)

    def test_queue_html_renders_evidence_cards_and_batch_controls(self):
        client = TestClient(app)
        tok = sign_review_token("*")
        res = client.get(
            f"/api/audit-review/queue?token={tok}&limit=5",
            headers={"Accept": "text/html"},
        )
        self.assertEqual(res.status_code, 200)
        body = res.text
        self.assertIn("How to decide on Representative Network Labels:", body)
        self.assertIn('id="batch-approve-btn"', body)
        self.assertIn('id="batch-reject-btn"', body)
        self.assertIn('data-select-mode="unflagged"', body)
        self.assertIn('class="cand-select"', body)
        self.assertIn("Why proposed:", body)
        self.assertIn("Verified Public Source Citations", body)
        self.assertIn("Inspect Live Portfolio on They Own WHAT??", body)

        js_res = client.get("/api/audit-review/queue.js")
        self.assertEqual(js_res.status_code, 200)
        self.assertIn("label-candidate:batch:", js_res.text)

    def test_batch_approve_and_undo_endpoint(self):
        client = TestClient(app)
        tok = sign_review_token("*")
        approved_calls = []
        reverted_calls = []

        def fake_approve(_conn, cid):
            approved_calls.append(cid)
            return {
                "id": cid,
                "jurisdiction": "oh",
                "suggested_operator_name": f"Operator {cid}",
                "prior_profile": {"operator_name": f"Old {cid}"},
            }

        def fake_revert(_conn, cid, prior_profile=None):
            reverted_calls.append((cid, prior_profile))
            return {"id": cid}

        with patch("updater.post_rebuild_label_audit.approve_candidate", side_effect=fake_approve), patch(
            "updater.post_rebuild_label_audit.revert_candidate", side_effect=fake_revert
        ):
            res = client.post(
                "/api/audit-review/act",
                json={
                    "token": tok,
                    "item_key": "label-candidate:batch:101,102",
                    "decision": "approve",
                    "title": "Batch test",
                    "domain": "Representative Label Audit",
                },
            )
            self.assertEqual(res.status_code, 200, res.text)
            payload = res.json()
            self.assertEqual(approved_calls, [101, 102])
            self.assertEqual(payload.get("appliedIds"), [101, 102])
            undo_desc = payload.get("undoDescriptor")
            self.assertIsNotNone(undo_desc)

            undo_res = client.post(
                "/api/audit-review/act",
                json={
                    "token": tok,
                    "item_key": "label-candidate:batch:101,102",
                    "decision": "undo",
                    "undo_descriptor": undo_desc,
                },
            )
            self.assertEqual(undo_res.status_code, 200, undo_res.text)
            self.assertEqual(
                reverted_calls,
                [(101, {"operator_name": "Old 101"}), (102, {"operator_name": "Old 102"})],
            )


if __name__ == "__main__":
    unittest.main()
