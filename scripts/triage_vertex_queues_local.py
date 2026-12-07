#!/usr/bin/env python3
"""
scripts/triage_vertex_queues_local.py
=====================================
100% local zero-GCP queue triage & learned-rule distillation:
  1. Filters `network_web_merge_candidates` (48,836 rows) into clean
     `verified_candidate` vs `filtered_noise` (removing generic LLC stopwords
     like "MANAGER LLC" and false directional/saint-prefix address collisions
     like "65 ST NICHOLAS AVE" vs "65 ST MARKS PLACE").
  2. Distills unambiguous high-severity `vertex_false_bridge_findings`
     (explicit CMRA/tax-servicer hubs and unmistakable non-residential
     institutions/utilities/retailers) into `docs/benchmarks/learned_linking_rules.json`
     and PostgreSQL `network_linking_rules`.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor, execute_values

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from api.linking_rules import (  # noqa: E402
    ensure_linking_rules_tables,
    reload_learned_rules,
    upsert_learned_rule,
)
from api.shared_utils import (  # noqa: E402
    looks_like_person_owner,
    normalize_mailing_address_coarse,
)

GENERIC_LLC_STOPWORDS = frozenset({
    "MANAGER", "HOLDINGS", "HOLDING", "PROPERTIES", "PROPERTY", "REALTY",
    "MANAGEMENT", "MGMT", "INVESTMENTS", "INVESTMENT", "DEVELOPMENT",
    "DEVELOPMENTS", "CAPITAL", "PARTNERS", "GROUP", "ASSOCIATES",
    "VENTURES", "ENTERPRISES", "LLC", "LLP", "LP", "INC", "INCORPORATED",
    "CORP", "CORPORATION", "CO", "COMPANY", "TRUST", "OWNER", "BORROWER",
    "FUND", "ASSET", "ASSETS", "SERVICES", "SERVICE", "RESIDENTIAL",
    "HOUSING", "HOMES", "HOME", "APARTMENTS", "APTS", "COMMUNITIES",
    "LIMITED", "PARTNERSHIP", "GENERAL", "PARTNER", "GP", "THE", "OF",
    "AND", "FOR", "AT", "IN", "ON", "A", "AN", "REAL", "ESTATE",
})

DIRECTIONALS = frozenset({"N", "S", "E", "W", "NE", "NW", "SE", "SW", "NORTH", "SOUTH", "EAST", "WEST"})
SAINT_OR_MOUNT = frozenset({"ST", "SAINT", "MT", "MOUNT", "FT", "FORT"})
STREET_SUFFIXES = frozenset({
    "ST", "STREET", "AVE", "AVENUE", "RD", "ROAD", "BLVD", "BOULEVARD",
    "DR", "DRIVE", "LN", "LANE", "PL", "PLACE", "CT", "COURT", "CIR",
    "CIRCLE", "PKWY", "PARKWAY", "TER", "TERRACE", "WAY", "HWY", "HIGHWAY",
    "SQ", "SQUARE", "ALY", "ALLEY", "TRL", "TRAIL", "PLZ", "PLAZA",
})

CMRA_REASON_RE = re.compile(
    r"(ups\s*store|cmra|mailbox|mail\s*drop|regus|virtual\s*office|"
    r"registered\s*agent|tax\s*servicer|c/o\s*canon|corelogic|lereta|"
    r"\bcsc\b|\bct\s*corp|incorp|legalzoom|earth\s*class\s*mail|anytime\s*mailbox)",
    re.IGNORECASE,
)

UNAMBIGUOUS_NON_LANDLORD_RE = re.compile(
    r"\b(WALMART|WALGREENS|CVS\b|MCDONALD|TARGET\s+CORP|HOME\s+DEPOT|LOWE'?S|"
    r"STARBUCKS|EXXON|CHEVRON|SHELL\s+OIL|BANK\s+OF\s+AMERICA|WELLS\s+FARGO|"
    r"JPMORGAN|CITIBANK|CONSOLIDATED\s+EDISON|EVERSOURCE|UNITED\s+ILLUMINATING|"
    r"DUKE\s+ENERGY|VERIZON|AT&T|COMCAST|RAILROAD|TRANSIT\s+AUTHORITY|"
    r"SCHOOL\s+DISTRICT|BOARD\s+OF\s+EDUCATION|DIOCESE|ARCHDIOCESE|"
    r"CITY\s+OF\s+[A-Z]+|TOWN\s+OF\s+[A-Z]+|STATE\s+OF\s+[A-Z]+|"
    r"UNITED\s+STATES\s+POSTAL|CHURCH\s+OF)\b",
    re.IGNORECASE,
)

RESIDENTIAL_EXCLUSION_RE = re.compile(
    r"\b(HOUSING|APARTMENT|APARTMENTS|RESIDENTIAL|HOMES|REALTY|PROPERTIES|"
    r"TOWERS|VILLAGE|GARDENS|MANOR|COMMONS|SENIOR|AFFORDABLE)\b",
    re.IGNORECASE,
)


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@127.0.0.1:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


def _is_generic_llc(name: str) -> bool:
    tokens = re.findall(r"[A-Z0-9]+", str(name or "").upper())
    distinctive = [t for t in tokens if t not in GENERIC_LLC_STOPWORDS and not t.isdigit()]
    if not distinctive:
        return True
    if len(distinctive) == 1 and len(distinctive[0]) < 4:
        return True
    return False


def _extract_street_sig(addr: str) -> Optional[Tuple[str, str, str]]:
    """Return (street_num, primary_street_token, suffix_token) or None."""
    tokens = re.findall(r"[A-Z0-9]+", str(addr or "").upper())
    if len(tokens) < 2 or not tokens[0].isdigit():
        return None
    num = tokens[0]
    idx = 1
    if idx < len(tokens) and tokens[idx] in DIRECTIONALS:
        idx += 1
    if idx >= len(tokens):
        return None
    # Handle "ST NICHOLAS" / "SAINT JAMES" / "MT VERNON" so "ST" isn't treated as the sole street name
    if tokens[idx] in SAINT_OR_MOUNT and (idx + 1) < len(tokens) and tokens[idx + 1] not in STREET_SUFFIXES:
        street = f"{tokens[idx]}_{tokens[idx + 1]}"
        idx += 2
    else:
        street = tokens[idx]
        idx += 1
    suffix = ""
    for tok in tokens[idx:]:
        if tok in STREET_SUFFIXES:
            suffix = tok[:2]
            break
    return num, street, suffix


def _extract_cited_addr_from_snippet(snippet: str) -> str:
    m = re.search(r"Publicly listed property\s+'[^']*'\s+\(([^)]+)\)\s+matched parcel", str(snippet or ""))
    return m.group(1) if m else ""


def triage_merge_candidates(conn) -> Dict[str, int]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, match_kind, matched_entity, matched_address, target_display_name, evidence_snippet
            FROM network_web_merge_candidates
            """
        )
        rows = cur.fetchall()

    updates: List[Tuple[str, int]] = []
    counts = {"verified_candidate": 0, "filtered_noise": 0}

    for r in rows:
        kind = r["match_kind"]
        keep = False
        if kind == "cited_affiliate_llc":
            keep = not _is_generic_llc(r.get("matched_entity") or "")
        elif kind == "cited_property_address":
            cited_raw = _extract_cited_addr_from_snippet(r.get("evidence_snippet") or "")
            sig_cited = _extract_street_sig(cited_raw)
            sig_match = _extract_street_sig(r.get("matched_address") or "")
            if sig_cited and sig_match:
                num_ok = sig_cited[0] == sig_match[0]
                street_ok = sig_cited[1] == sig_match[1]
                # Require matching street number + primary street token (incl. ST_NICHOLAS vs ST_MARKS)
                if num_ok and street_ok:
                    # If target is an individual person owner, require matching street suffix too if both have one
                    if looks_like_person_owner(r.get("target_display_name") or ""):
                        if sig_cited[2] and sig_match[2] and sig_cited[2] != sig_match[2]:
                            keep = False
                        else:
                            keep = True
                    else:
                        keep = True

        new_status = "verified_candidate" if keep else "filtered_noise"
        counts[new_status] += 1
        updates.append((new_status, int(r["id"])))

    with conn.cursor() as cur:
        cur.execute("CREATE TEMP TABLE _nwmc_upd (status TEXT, id BIGINT) ON COMMIT DROP;")
        execute_values(cur, "INSERT INTO _nwmc_upd VALUES %s", updates, page_size=5000)
        cur.execute(
            """
            UPDATE network_web_merge_candidates m
            SET status = u.status
            FROM _nwmc_upd u
            WHERE m.id = u.id AND m.status IS DISTINCT FROM u.status
            """
        )
    conn.commit()
    return counts


def distill_false_bridge_rules(conn) -> Dict[str, int]:
    ensure_linking_rules_tables(conn)
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT jurisdiction, network_key, display_name, issue_type, reason, sample_entities, sample_addresses
            FROM vertex_false_bridge_findings
            WHERE severity = 'high'
              AND issue_type IN ('undetected_cmra_or_agent_hub', 'non_landlord_institution')
            """
        )
        rows = cur.fetchall()

    promoted = {"third_party_hub_block": 0, "non_landlord_entity_block": 0}
    seen_keys = set()

    for r in rows:
        itype = r["issue_type"]
        reason = str(r.get("reason") or "")
        jur = str(r.get("jurisdiction") or "")

        if itype == "undetected_cmra_or_agent_hub" and CMRA_REASON_RE.search(reason):
            addrs = r.get("sample_addresses") or []
            if isinstance(addrs, list):
                for raw_a in addrs:
                    coarse = normalize_mailing_address_coarse(str(raw_a or ""))
                    if coarse and len(coarse) >= 10 and ("hub", coarse) not in seen_keys:
                        # Only promote if the address text itself or reason matches the hub signature
                        if CMRA_REASON_RE.search(str(raw_a or "")) or len(addrs) == 1:
                            seen_keys.add(("hub", coarse))
                            upsert_learned_rule(
                                conn,
                                "third_party_hub_block",
                                coarse,
                                "",
                                scope="global",
                                discovered_in=jur,
                                evidence={
                                    "source": "vertex_10x_audit_20261206",
                                    "network_key": r["network_key"],
                                    "reason": reason[:280],
                                },
                            )
                            promoted["third_party_hub_block"] += 1

        elif itype == "non_landlord_institution":
            cands = [r.get("display_name") or ""] + list(r.get("sample_entities") or [])
            for ent in cands:
                ent_u = " ".join(str(ent or "").upper().split())
                if (
                    len(ent_u) >= 6
                    and UNAMBIGUOUS_NON_LANDLORD_RE.search(ent_u)
                    and not RESIDENTIAL_EXCLUSION_RE.search(ent_u)
                    and ("ent", ent_u) not in seen_keys
                ):
                    seen_keys.add(("ent", ent_u))
                    upsert_learned_rule(
                        conn,
                        "non_landlord_entity_block",
                        ent_u,
                        "",
                        scope="global",
                        discovered_in=jur,
                        evidence={
                            "source": "vertex_10x_audit_20261206",
                            "network_key": r["network_key"],
                            "reason": reason[:280],
                        },
                    )
                    promoted["non_landlord_entity_block"] += 1

    conn.commit()
    reload_learned_rules(conn)
    return promoted


def main() -> int:
    conn = psycopg2.connect(_resolve_db_url())
    mc_counts = triage_merge_candidates(conn)
    rule_counts = distill_false_bridge_rules(conn)
    conn.close()
    print(f"✅ Triaged network_web_merge_candidates: {mc_counts}", flush=True)
    print(f"✅ Distilled high-confidence rules from vertex_false_bridge_findings: {rule_counts}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
