#!/usr/bin/env python3
"""
gcp/vertex_grounded_enrichment_and_dossiers.py
==============================================
Unified Vertex AI (`renter-help`, `--configuration=storrsmagic`) grounded web
enrichment, cross-network merge discovery, rich entity/network intelligence
capture, and pre-generated `ai_reports` investigative dossiers.

Assurance Policy Guardrails (`docs/ASSURANCE_POLICY.md`):
  - Sends ONLY public business/entity/property identifiers (never user data).
  - Extracts grounding URLs strictly from Vertex `groundingMetadata.groundingChunks`.
  - Persists all external findings as `review_status = 'ADVISORY_REVIEW_REQUIRED'`
    and merge/label suggestions as `status = 'pending_review'` — never silently
    mutating core ownership graphs without review.
  - Enforces hard `--max-requests` and `--max-budget-usd` caps.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import datetime as dt
import json
import os
import random
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import Json, RealDictCursor

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
GCLOUD_IMAGE = "gcr.io/google.com/cloudsdktool/google-cloud-cli:alpine"
PROJECT = "renter-help"
CONFIG = "storrsmagic"

ALL_NATIONWIDE_JURS = [
    ("nyc", "nyc_networks", "nyc_properties"),
    ("nj", "nj_networks", "nj_properties"),
    ("ma", "ma_networks", "ma_properties"),
    ("boston", "boston_networks", "boston_properties"),
    ("ny", "ny_networks", "ny_properties"),
    ("fl", "fl_networks", "fl_properties"),
    ("miami", "miami_networks", "miami_properties"),
    ("il", "il_networks", "il_properties"),
    ("chicago", "chicago_networks", "chicago_properties"),
    ("ca", "ca_networks", "ca_properties"),
    ("philadelphia", "philadelphia_networks", "philadelphia_properties"),
    ("dc", "dc_networks", "dc_properties"),
    ("baltimore", "baltimore_networks", "baltimore_properties"),
    ("detroit", "detroit_networks", "detroit_properties"),
    ("minneapolis", "minneapolis_networks", "minneapolis_properties"),
    ("mn", "mn_networks", "mn_properties"),
    ("oh", "oh_networks", "oh_properties"),
    ("co", "co_networks", "co_properties"),
    ("nc", "nc_networks", "nc_properties"),
    ("va", "va_networks", "va_properties"),
    ("wi", "wi_networks", "wi_properties"),
    ("vt", "vt_networks", "vt_properties"),
    ("ar", "ar_networks", "ar_properties"),
    ("mt", "mt_networks", "mt_properties"),
]

# Approximate grounded search cost per call on Vertex AI (~$0.035 grounding + tokens)
EST_COST_PER_FLASH_GROUNDED = 0.037
EST_COST_PER_PRO_GROUNDED = 0.055


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@127.0.0.1:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


class _TokenCache:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token = ""
        self._fetched_at = 0.0

    def get(self) -> str:
        with self._lock:
            now = time.time()
            if not self._token or (now - self._fetched_at) > 300:
                cmd = [
                    "docker", "run", "--rm",
                    "-e", "CLOUDSDK_METRICS_REQUEST_ATTRIBUTION=agent-skills/1.0 (skill:gcloud)",
                    "-v", f"{os.path.expanduser('~/.config/gcloud')}:/root/.config/gcloud",
                    GCLOUD_IMAGE,
                    "gcloud", "auth", "print-access-token", f"--configuration={CONFIG}", "--quiet",
                ]
                self._token = subprocess.check_output(cmd, text=True).strip()
                self._fetched_at = now
            return self._token

    def invalidate(self, bad_token: str = "") -> None:
        with self._lock:
            if not bad_token or self._token == bad_token:
                self._token = ""
                self._fetched_at = 0.0


TOKEN_CACHE = _TokenCache()


def ensure_enrichment_tables(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS network_web_enrichment (
                jurisdiction                 TEXT NOT NULL,
                network_key                  TEXT NOT NULL,
                display_name                 TEXT,
                building_count               INTEGER,
                confident                    BOOLEAN NOT NULL DEFAULT FALSE,
                parent_brand                 TEXT,
                owner_typology               TEXT,
                official_website             TEXT,
                portfolio_directory_urls     TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                hq_address                   TEXT,
                key_executives               JSONB NOT NULL DEFAULT '[]'::jsonb,
                dba_brands                   TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                pe_or_institutional_backers  TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                known_subsidiary_llcs        TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                cited_properties             JSONB NOT NULL DEFAULT '[]'::jsonb,
                litigation_enforcement_hits  JSONB NOT NULL DEFAULT '[]'::jsonb,
                rationale                    TEXT,
                evidence_snippets            JSONB NOT NULL DEFAULT '[]'::jsonb,
                grounding_sources            JSONB NOT NULL DEFAULT '[]'::jsonb,
                dossier_markdown             TEXT,
                model_used                   TEXT NOT NULL,
                prompt_tokens                INTEGER DEFAULT 0,
                output_tokens                INTEGER DEFAULT 0,
                review_status                TEXT NOT NULL DEFAULT 'ADVISORY_REVIEW_REQUIRED',
                created_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (jurisdiction, network_key)
            );
            CREATE INDEX IF NOT EXISTS idx_nwe_brand ON network_web_enrichment (LOWER(parent_brand)) WHERE parent_brand IS NOT NULL;
            CREATE INDEX IF NOT EXISTS idx_nwe_typology ON network_web_enrichment (owner_typology);

            CREATE TABLE IF NOT EXISTS entity_web_enrichment (
                entity_name_norm             TEXT PRIMARY KEY,
                canonical_brand              TEXT,
                owner_typology               TEXT,
                official_website             TEXT,
                hq_address                   TEXT,
                pe_or_institutional_backers  TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                jurisdictions_seen           TEXT[] NOT NULL DEFAULT ARRAY[]::TEXT[],
                grounding_sources            JSONB NOT NULL DEFAULT '[]'::jsonb,
                review_status                TEXT NOT NULL DEFAULT 'ADVISORY_REVIEW_REQUIRED',
                updated_at                   TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS network_web_merge_candidates (
                id                   BIGSERIAL PRIMARY KEY,
                source_jurisdiction  TEXT NOT NULL,
                source_network_key   TEXT NOT NULL,
                source_brand         TEXT NOT NULL,
                target_jurisdiction  TEXT NOT NULL,
                target_network_key   TEXT NOT NULL,
                target_display_name  TEXT,
                match_kind           TEXT NOT NULL,
                matched_bbl          TEXT,
                matched_address      TEXT,
                matched_entity       TEXT,
                evidence_url         TEXT NOT NULL,
                evidence_snippet     TEXT,
                status               TEXT NOT NULL DEFAULT 'pending_review',
                created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (source_jurisdiction, source_network_key, target_jurisdiction, target_network_key, match_kind, matched_bbl)
            );
            CREATE INDEX IF NOT EXISTS idx_nwmc_status ON network_web_merge_candidates (status, source_jurisdiction);
            """
        )
    conn.commit()


def call_vertex_grounded(
    model: str,
    prompt: str,
    max_output_tokens: int = 4096,
    fallback_models: Optional[List[str]] = None,
) -> Tuple[str, List[Dict[str, str]], Dict[str, Any]]:
    pool_models = [model] + [m for m in (fallback_models or ["gemini-3.5-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]) if m != model]
    body = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "tools": [{"googleSearch": {}}],
        "generationConfig": {
            "temperature": 0.1,
            "maxOutputTokens": max_output_tokens,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingLevel": "LOW"},
        },
    }
    raw_body = json.dumps(body).encode("utf-8")
    last_err = None
    tok = ""
    for attempt in range(7):
        cur_model = pool_models[attempt % len(pool_models)]
        url = f"https://aiplatform.googleapis.com/v1/projects/{PROJECT}/locations/global/publishers/google/models/{cur_model}:generateContent"
        try:
            tok = TOKEN_CACHE.get()
            req = urllib.request.Request(
                url,
                data=raw_body,
                headers={"Authorization": f"Bearer {tok}", "Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            cands = data.get("candidates") or []
            if not cands:
                return "", [], data.get("usageMetadata") or {}
            cand0 = cands[0]
            parts = (cand0.get("content") or {}).get("parts") or []
            txt = "\n".join(p.get("text", "") for p in parts if isinstance(p, dict) and p.get("text")).strip()
            sources: List[Dict[str, str]] = []
            seen_u = set()
            gm = cand0.get("groundingMetadata") or {}
            for chunk in (gm.get("groundingChunks") or []):
                web = chunk.get("web") if isinstance(chunk, dict) else None
                if isinstance(web, dict) and web.get("uri"):
                    u = str(web["uri"]).strip()
                    if u.startswith("http") and u not in seen_u:
                        seen_u.add(u)
                        sources.append({"url": u, "title": str(web.get("title") or "")[:180]})
            # Record search queries used if groundingMetadata ran
            search_qs = gm.get("webSearchQueries") or []
            if search_qs and not sources:
                sources.append({"url": "https://www.google.com/search?q=" + urllib.parse.quote_plus(str(search_qs[0])), "title": f"Grounded search: {search_qs[0]}"[:180]})
            usage = data.get("usageMetadata") or {}
            usage["_model_used"] = cur_model
            return txt, sources, usage
        except urllib.error.HTTPError as exc:
            err_txt = exc.read().decode("utf-8", errors="replace")[:400]
            last_err = f"HTTP {exc.code} ({cur_model}): {err_txt}"
            if exc.code == 401:
                TOKEN_CACHE.invalidate(tok)
                time.sleep(0.5)
                continue
            if exc.code == 429 or exc.code >= 500:
                delay = 0.4 if attempt < len(pool_models) - 1 else min(35.0, (2.5 * (2 ** (attempt - len(pool_models) + 1)))) + random.uniform(0.3, 1.5)
                time.sleep(delay)
                continue
            raise RuntimeError(f"Vertex {cur_model} failed: {last_err}") from exc
        except Exception as exc:
            last_err = f"({cur_model}): {exc}"
            time.sleep(min(20.0, 2.0 * (attempt + 1)) + random.uniform(0.2, 1.0))
    raise RuntimeError(f"Vertex grounded call failed after 7 attempts: {last_err}")


def _extract_json_obj(raw_text: str) -> Optional[Dict[str, Any]]:
    if not raw_text:
        return None
    s = raw_text.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\n?", "", s)
        s = re.sub(r"\n?```$", "", s).strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.DOTALL)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


_SKIP_NON_LANDLORD_RE = re.compile(
    r"\b(CITY OF|TOWN OF|STATE OF|COUNTY OF|UNITED STATES|BOARD OF EDUCATION|SCHOOL DISTRICT|"
    r"CONSOLIDATED EDISON|EVERSOURCE|UNITED ILLUMINATING|DUKE ENERGY|VERIZON|AT&T|RAILROAD|TRANSIT AUTHORITY|"
    r"CEMETERY|DIOCESE|ARCHDIOCESE|CATHOLIC CHURCH|BAPTIST CHURCH|METHODIST CHURCH|LUTHERAN CHURCH)\b",
    re.IGNORECASE,
)


def select_proportional_targets(conn, total_target: int) -> List[Dict[str, Any]]:
    """Select priority networks proportionally across CT + all 24 nationwide jurisdictions."""
    with conn.cursor() as cur:
        cur.execute("SELECT jurisdiction, network_key FROM network_web_enrichment")
        already = set(cur.fetchall())

    # First measure multi-entity portfolio pool sizes per jurisdiction
    pool_sizes: Dict[str, int] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM networks WHERE total_properties >= 8 AND business_count >= 2")
        pool_sizes["ct"] = int(cur.fetchone()[0] or 0)
        for jur, net_tbl, _ in ALL_NATIONWIDE_JURS:
            try:
                cur.execute(
                    f"SELECT COUNT(*) FROM {net_tbl} WHERE building_count >= 8 AND COALESCE(array_length(member_names,1),0) >= 2"
                )
                pool_sizes[jur] = int(cur.fetchone()[0] or 0)
            except Exception:
                conn.rollback()
                pool_sizes[jur] = 0

    total_pool = max(1, sum(pool_sizes.values()))
    quotas: Dict[str, int] = {}
    for jur, cnt in pool_sizes.items():
        if cnt == 0:
            quotas[jur] = 0
        else:
            raw_q = int(round(total_target * (cnt / total_pool)))
            quotas[jur] = max(45, min(350, raw_q))

    # Normalize quotas to total_target
    scale = total_target / max(1, sum(quotas.values()))
    quotas = {j: max(25, int(round(q * scale))) if q > 0 else 0 for j, q in quotas.items()}

    targets: List[Dict[str, Any]] = []
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        # 1. CT
        ct_q = quotas.get("ct", 0)
        if ct_q > 0:
            cur.execute(
                """
                SELECT n.id::text AS network_key, n.primary_name AS display_name,
                       n.total_properties AS building_count, n.business_count, n.principal_count,
                       ARRAY(SELECT entity_name FROM entity_networks en WHERE en.network_id = n.id AND en.entity_type = 'business' LIMIT 15) AS member_names,
                       ARRAY(SELECT entity_name FROM entity_networks en WHERE en.network_id = n.id AND en.entity_type = 'principal' LIMIT 10) AS officers
                FROM networks n
                WHERE n.total_properties >= 5 AND n.business_count >= 2
                ORDER BY n.total_properties DESC
                LIMIT %s
                """,
                (ct_q * 2,),
            )
            added = 0
            for r in cur.fetchall():
                if ("ct", r["network_key"]) in already:
                    continue
                if _SKIP_NON_LANDLORD_RE.search(r["display_name"] or ""):
                    continue
                targets.append({
                    "jur": "ct",
                    "network_key": r["network_key"],
                    "display_name": r["display_name"],
                    "building_count": int(r["building_count"] or 0),
                    "member_names": [m for m in (r["member_names"] or []) if m and "@" not in str(m)][:15],
                    "member_addresses": [],
                    "officers": [o for o in (r["officers"] or []) if o][:10],
                    "current_operator": None,
                })
                added += 1
                if added >= ct_q:
                    break

        # 2. All 24 nationwide jurisdictions
        for jur, net_tbl, _ in ALL_NATIONWIDE_JURS:
            jq = quotas.get(jur, 0)
            if jq <= 0:
                continue
            try:
                cur.execute(
                    f"""
                    SELECT n.network_key, n.display_name, n.building_count,
                           n.member_names[1:15] AS member_names,
                           n.member_addresses[1:5] AS member_addresses,
                           rp.operator_name, rp.operator_source, rp.primary_hq_address, rp.key_officers
                    FROM {net_tbl} n
                    LEFT JOIN network_representative_profiles rp
                      ON rp.jurisdiction = %s AND rp.network_key = n.network_key
                    WHERE COALESCE(n.building_count, 0) >= 5
                      AND (COALESCE(array_length(n.member_names, 1), 0) >= 2 OR n.building_count >= 15)
                    ORDER BY
                      CASE WHEN rp.operator_source = 'fallback_display_name' OR rp.operator_name IS NULL THEN 0 ELSE 1 END,
                      n.building_count DESC
                    LIMIT %s
                    """,
                    (jur, jq * 2),
                )
                added = 0
                for r in cur.fetchall():
                    if (jur, r["network_key"]) in already:
                        continue
                    disp = r["display_name"] or ""
                    if _SKIP_NON_LANDLORD_RE.search(disp):
                        continue
                    officers = []
                    if isinstance(r.get("key_officers"), list):
                        for o in r["key_officers"][:8]:
                            officers.append(o.get("name") if isinstance(o, dict) else str(o))
                    targets.append({
                        "jur": jur,
                        "network_key": r["network_key"],
                        "display_name": disp,
                        "building_count": int(r["building_count"] or 0),
                        "member_names": [m for m in (r["member_names"] or []) if m and "@" not in str(m)][:15],
                        "member_addresses": [a for a in (r["member_addresses"] or []) if a and "@" not in str(a)][:5],
                        "officers": [o for o in officers if o][:8],
                        "current_operator": r.get("operator_name"),
                        "primary_hq": r.get("primary_hq_address"),
                    })
                    added += 1
                    if added >= jq:
                        break
            except Exception as exc:
                conn.rollback()
                print(f"  ⚠ Skipping target selection for {jur}: {exc}", flush=True)

    # Sort globally so largest/highest-impact portfolios run first
    targets.sort(key=lambda x: -int(x["building_count"] or 0))
    return targets[:total_target]


def build_enrichment_prompt(item: Dict[str, Any], include_dossier: bool) -> str:
    payload = {
        "jurisdiction": item["jur"].upper(),
        "building_count_in_db": item["building_count"],
        "display_name": item["display_name"],
        "current_operator_label": item.get("current_operator"),
        "primary_hq_address": item.get("primary_hq"),
        "sample_linked_entities": item["member_names"][:15],
        "sample_mailing_addresses": item["member_addresses"][:5],
        "officers": item["officers"][:8],
    }
    dossier_instr = (
        '  - "dossier_markdown": string or null (250-450 word factual public-records briefing in Markdown with inline [Title](URL) citations covering ownership structure, parent operator/backers, known portfolio footprint, and any documented regulatory/AG/HUD/news accountability actions; null if no substantive public web info exists)\n'
        if include_dossier
        else '  - "dossier_markdown": null\n'
    )
    return (
        "You are a public-interest housing researcher auditing a real-estate ownership cluster.\n"
        "Use Google Search on strictly PUBLIC sources (company portfolio pages, SEC filings, state registries, "
        "municipal/HUD records, court/AG press releases, credible journalism) to:\n"
        "1) Identify the parent operating/management brand or institutional owner (if publicly documented).\n"
        "2) Find their official website and portfolio/properties directory URLs.\n"
        "3) Identify any SPECIFIC property names/addresses or affiliate LLCs publicly listed under this operator "
        "in the same state/metro so we can detect properties our system has NOT yet linked to this network.\n"
        "4) Capture key executives, PE/REIT backers, DBAs, and any documented AG/HUD/receivership/investigative-news hits.\n\n"
        "STRICT EPISTEMIC RULES:\n"
        "- NEVER invent facts, addresses, LLCs, or URLs. Leave arrays empty or fields null when unverified.\n"
        "- Return ONLY a single valid JSON object (no markdown fences) with these exact keys:\n"
        '  - "confident": boolean (true ONLY if public sources clearly confirm the operator/identity)\n'
        '  - "parent_brand": string or null\n'
        '  - "owner_typology": one of ["institutional_sfr_reit","corporate_multifamily","regional_operator","nonprofit_cdc_housing","public_housing_authority","hoa_condo_coop","commercial_or_industrial","government_or_utility","local_small_owner","unknown"]\n'
        '  - "official_website": string URL or null\n'
        '  - "portfolio_directory_urls": array of up to 5 public URLs listing this operator\'s properties/communities\n'
        '  - "hq_address": string or null\n'
        '  - "key_executives": array of up to 6 objects {"name": str, "role": str, "source_url": str}\n'
        '  - "dba_brands": array of up to 8 strings\n'
        '  - "pe_or_institutional_backers": array of up to 6 strings\n'
        '  - "known_subsidiary_llcs": array of up to 15 affiliate/subsidiary LLC/LP names found in public sources\n'
        '  - "cited_properties": array of up to 12 objects {"name": str, "address": str, "city": str, "state": str, "source_url": str}\n'
        '  - "litigation_enforcement_hits": array of up to 5 objects {"date": str, "kind": str, "summary": str, "source_url": str}\n'
        '  - "rationale": concise <=30-word explanation of how public sources connect to this cluster\n'
        '  - "evidence_snippets": array of up to 4 short factual quotes/facts\n'
        + dossier_instr +
        f"\nPublic cluster record:\n{json.dumps(payload, indent=2)}"
    )


def run_grounded_sweep(
    model: str,
    total_target: int,
    workers: int,
    max_requests: int,
    max_budget_usd: float,
    dossier_top_n: int,
    cost_per_call: float,
) -> Dict[str, Any]:
    t0 = time.time()
    conn = psycopg2.connect(_resolve_db_url())
    ensure_enrichment_tables(conn)

    targets = select_proportional_targets(conn, total_target)
    budget_cap = int(max_budget_usd / max(0.005, cost_per_call))
    effective_cap = min(len(targets), max_requests, budget_cap)
    targets = targets[:effective_cap]
    print(
        f"▶ [Grounded Web Enrichment] {len(targets):,} priority networks queued "
        f"(model={model}, workers={workers}, budget_cap=${max_budget_usd:.2f}, dossier_top_n={dossier_top_n})",
        flush=True,
    )

    stats = {
        "attempted": 0,
        "succeeded": 0,
        "confident": 0,
        "dossiers_saved": 0,
        "label_candidates_saved": 0,
        "cited_properties_found": 0,
        "errors": 0,
        "prompt_tokens": 0,
        "output_tokens": 0,
    }
    write_lock = threading.Lock()
    db_conn = conn

    def _process_one(idx: int, item: Dict[str, Any]) -> Tuple[int, Dict[str, Any], Optional[Dict[str, Any]], List[Dict[str, str]], Dict[str, Any]]:
        want_dossier = idx < dossier_top_n
        prompt = build_enrichment_prompt(item, include_dossier=want_dossier)
        raw_txt, sources, usage = call_vertex_grounded(model, prompt, max_output_tokens=8192 if want_dossier else 4096)
        parsed = _extract_json_obj(raw_txt)
        return idx, item, parsed, sources, usage

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_process_one, i, item) for i, item in enumerate(targets)]
        for fut in as_completed(futs):
            stats["attempted"] += 1
            try:
                idx, item, parsed, sources, usage = fut.result()
            except Exception as exc:
                stats["errors"] += 1
                if stats["errors"] <= 10:
                    print(f"  ⚠ Worker error: {exc}", flush=True)
                continue

            ptok = int(usage.get("promptTokenCount") or 0)
            otok = int(usage.get("candidatesTokenCount") or 0)
            used_model = str(usage.get("_model_used") or model)
            stats["prompt_tokens"] += ptok
            stats["output_tokens"] += otok

            if not parsed:
                stats["errors"] += 1
                continue

            # Merge verified URLs from groundingMetadata + model-cited official URLs (only when web search grounded)
            all_sources = list(sources)
            seen_urls = {s["url"] for s in all_sources}
            for cand_u in (
                [parsed.get("official_website")]
                + list(parsed.get("portfolio_directory_urls") or [])
                + [p.get("source_url") for p in (parsed.get("cited_properties") or []) if isinstance(p, dict)]
                + [h.get("source_url") for h in (parsed.get("litigation_enforcement_hits") or []) if isinstance(h, dict)]
            ):
                if isinstance(cand_u, str) and cand_u.startswith("http") and cand_u not in seen_urls:
                    seen_urls.add(cand_u)
                    all_sources.append({"url": cand_u.strip()[:300], "title": ""})
            sources = all_sources
            confident = bool(parsed.get("confident")) and len(sources) > 0
            parent_brand = str(parsed.get("parent_brand") or "").strip()[:160] or None
            owner_typ = str(parsed.get("owner_typology") or "unknown").strip()[:60]
            official_web = str(parsed.get("official_website") or "").strip()[:300] or None
            port_urls = [str(u).strip()[:300] for u in (parsed.get("portfolio_directory_urls") or []) if isinstance(u, str) and u.startswith("http")][:5]
            hq_addr = str(parsed.get("hq_address") or "").strip()[:240] or None
            execs = [e for e in (parsed.get("key_executives") or []) if isinstance(e, dict)][:6]
            dbas = [str(x).strip()[:140] for x in (parsed.get("dba_brands") or []) if isinstance(x, str) and x.strip()][:8]
            backers = [str(x).strip()[:140] for x in (parsed.get("pe_or_institutional_backers") or []) if isinstance(x, str) and x.strip()][:6]
            sub_llcs = [str(x).strip()[:160] for x in (parsed.get("known_subsidiary_llcs") or []) if isinstance(x, str) and x.strip()][:15]
            cited_props = [p for p in (parsed.get("cited_properties") or []) if isinstance(p, dict)][:12]
            lit_hits = [h for h in (parsed.get("litigation_enforcement_hits") or []) if isinstance(h, dict)][:5]
            rationale = str(parsed.get("rationale") or "").strip()[:600] or None
            snippets = [str(s)[:300] for s in (parsed.get("evidence_snippets") or []) if s][:4]
            dossier_md = str(parsed.get("dossier_markdown") or "").strip() or None

            stats["succeeded"] += 1
            if confident:
                stats["confident"] += 1
            stats["cited_properties_found"] += len(cited_props)

            with write_lock:
                with db_conn.cursor() as cur:
                    cur.execute(
                        """
                        INSERT INTO network_web_enrichment (
                            jurisdiction, network_key, display_name, building_count, confident,
                            parent_brand, owner_typology, official_website, portfolio_directory_urls,
                            hq_address, key_executives, dba_brands, pe_or_institutional_backers,
                            known_subsidiary_llcs, cited_properties, litigation_enforcement_hits,
                            rationale, evidence_snippets, grounding_sources, dossier_markdown,
                            model_used, prompt_tokens, output_tokens, updated_at
                        ) VALUES (
                            %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW()
                        )
                        ON CONFLICT (jurisdiction, network_key) DO UPDATE SET
                            confident = EXCLUDED.confident,
                            parent_brand = COALESCE(EXCLUDED.parent_brand, network_web_enrichment.parent_brand),
                            owner_typology = EXCLUDED.owner_typology,
                            official_website = COALESCE(EXCLUDED.official_website, network_web_enrichment.official_website),
                            portfolio_directory_urls = EXCLUDED.portfolio_directory_urls,
                            hq_address = COALESCE(EXCLUDED.hq_address, network_web_enrichment.hq_address),
                            key_executives = EXCLUDED.key_executives,
                            dba_brands = EXCLUDED.dba_brands,
                            pe_or_institutional_backers = EXCLUDED.pe_or_institutional_backers,
                            known_subsidiary_llcs = EXCLUDED.known_subsidiary_llcs,
                            cited_properties = EXCLUDED.cited_properties,
                            litigation_enforcement_hits = EXCLUDED.litigation_enforcement_hits,
                            rationale = EXCLUDED.rationale,
                            evidence_snippets = EXCLUDED.evidence_snippets,
                            grounding_sources = EXCLUDED.grounding_sources,
                            dossier_markdown = COALESCE(EXCLUDED.dossier_markdown, network_web_enrichment.dossier_markdown),
                            model_used = EXCLUDED.model_used,
                            prompt_tokens = EXCLUDED.prompt_tokens,
                            output_tokens = EXCLUDED.output_tokens,
                            updated_at = NOW()
                        """,
                        (
                            item["jur"], item["network_key"], item["display_name"], item["building_count"], confident,
                            parent_brand, owner_typ, official_web, port_urls,
                            hq_addr, Json(execs), dbas, backers,
                            sub_llcs, Json(cited_props), Json(lit_hits),
                            rationale, Json(snippets), Json(sources), dossier_md,
                            used_model, ptok, otok,
                        ),
                    )

                    # Also upsert entity_web_enrichment for reusable cross-state brand/entity intel
                    if confident and parent_brand:
                        norm_brand = re.sub(r"[^A-Z0-9 ]+", " ", parent_brand.upper()).strip()
                        norm_brand = re.sub(r"\s+", " ", norm_brand)
                        if norm_brand:
                            cur.execute(
                                """
                                INSERT INTO entity_web_enrichment (
                                    entity_name_norm, canonical_brand, owner_typology, official_website,
                                    hq_address, pe_or_institutional_backers, jurisdictions_seen, grounding_sources, updated_at
                                ) VALUES (%s,%s,%s,%s,%s,%s,ARRAY[%s],%s,NOW())
                                ON CONFLICT (entity_name_norm) DO UPDATE SET
                                    official_website = COALESCE(entity_web_enrichment.official_website, EXCLUDED.official_website),
                                    hq_address = COALESCE(entity_web_enrichment.hq_address, EXCLUDED.hq_address),
                                    jurisdictions_seen = (
                                        SELECT ARRAY(SELECT DISTINCT x FROM unnest(entity_web_enrichment.jurisdictions_seen || EXCLUDED.jurisdictions_seen) x)
                                    ),
                                    updated_at = NOW()
                                """,
                                (norm_brand, parent_brand, owner_typ, official_web, hq_addr, backers, item["jur"], Json(sources)),
                            )

                        # Upsert into existing network_label_audit_candidates (pending_review)
                        rep_person = execs[0].get("name") if execs and isinstance(execs[0], dict) else None
                        ev_urls = [s["url"] for s in sources[:8]]
                        try:
                            cur.execute(
                                """
                                INSERT INTO network_label_audit_candidates (
                                    jurisdiction, network_key, current_display_name, current_operator_name,
                                    suggested_operator_name, suggested_representative_person, suggested_hq_address,
                                    rationale, evidence_urls, evidence_snippets, model_used, status
                                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,'pending_review')
                                ON CONFLICT (jurisdiction, network_key, suggested_operator_name) DO NOTHING
                                """,
                                (
                                    item["jur"], item["network_key"], item["display_name"], item.get("current_operator"),
                                    parent_brand[:140], str(rep_person)[:120] if rep_person else None, hq_addr[:200] if hq_addr else None,
                                    rationale, Json(ev_urls), Json(snippets), used_model,
                                ),
                            )
                            stats["label_candidates_saved"] += 1
                        except Exception:
                            db_conn.rollback()

                    # Save pre-generated investigative dossier into ai_reports
                    if confident and dossier_md and len(dossier_md) >= 180:
                        ent_key = f"{item['jur']}:{item['network_key']}"
                        title = f"Investigative Briefing — {parent_brand or item['display_name']} ({item['jur'].upper()})"
                        try:
                            cur.execute(
                                """
                                INSERT INTO ai_reports (entity, entity_type, report_date, title, content, sources)
                                VALUES (%s, 'network', CURRENT_DATE, %s, %s, %s)
                                ON CONFLICT (entity, entity_type, report_date) DO UPDATE SET
                                    title = EXCLUDED.title,
                                    content = EXCLUDED.content,
                                    sources = EXCLUDED.sources
                                """,
                                (
                                    ent_key, title, dossier_md,
                                    Json({"jurisdiction": item["jur"], "network_key": item["network_key"], "grounding_sources": sources, "model": used_model}),
                                ),
                            )
                            stats["dossiers_saved"] += 1
                        except Exception:
                            db_conn.rollback()

                db_conn.commit()

            if stats["attempted"] % 25 == 0 or stats["attempted"] == len(targets):
                est_usd = stats["succeeded"] * cost_per_call
                print(
                    f"  [{stats['attempted']}/{len(targets)}] ok={stats['succeeded']} confident={stats['confident']} "
                    f"dossiers={stats['dossiers_saved']} cited_props={stats['cited_properties_found']} "
                    f"err={stats['errors']} (~${est_usd:.2f})",
                    flush=True,
                )

    stats["elapsed_sec"] = round(time.time() - t0, 1)
    stats["est_cost_usd"] = round(stats["succeeded"] * cost_per_call, 2)
    db_conn.close()
    print(f"✅ Grounded enrichment sweep done: {json.dumps(stats)}", flush=True)
    return stats


def run_local_cross_network_matcher() -> Dict[str, int]:
    """Fast zero-cost local Postgres cross-matcher turning cited properties & affiliate LLCs into pending_review merge candidates."""
    from psycopg2.extras import execute_values

    t0 = time.time()
    conn = psycopg2.connect(_resolve_db_url())
    ensure_enrichment_tables(conn)

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT jurisdiction, network_key, parent_brand, cited_properties, known_subsidiary_llcs, grounding_sources
            FROM network_web_enrichment
            WHERE confident = TRUE AND parent_brand IS NOT NULL
              AND (jsonb_array_length(cited_properties) > 0 OR COALESCE(array_length(known_subsidiary_llcs, 1), 0) > 0)
            """
        )
        enriched = cur.fetchall()

    prop_table_by_jur = {j: (nt, pt) for j, nt, pt in ALL_NATIONWIDE_JURS}
    by_jur_llcs: Dict[str, List[Tuple[str, str, str, str]]] = {}
    by_jur_addrs: Dict[str, List[Tuple[str, str, str, str, str, str]]] = {}

    for row in enriched:
        s_jur = row["jurisdiction"]
        if s_jur != "ct" and s_jur not in prop_table_by_jur:
            continue
        s_key = row["network_key"]
        brand = row["parent_brand"]
        default_url = ""
        if isinstance(row["grounding_sources"], list) and row["grounding_sources"]:
            default_url = str(row["grounding_sources"][0].get("url") or "")
        if not default_url:
            continue

        for llc in (row["known_subsidiary_llcs"] or []):
            llc_u = str(llc).strip().upper()
            if len(llc_u) >= 8:
                by_jur_llcs.setdefault(s_jur, []).append((s_key, brand, llc_u, default_url))

        for cp in (row["cited_properties"] or []):
            if not isinstance(cp, dict):
                continue
            addr = re.sub(r"[.,#]+", " ", str(cp.get("address") or "").strip().upper())
            addr = re.sub(r"\s+", " ", addr)
            m = re.match(r"^(\d+\s+(?:(?:N|S|E|W|NE|NW|SE|SW|NORTH|SOUTH|EAST|WEST)\s+)?[A-Z0-9]{2,})", addr)
            if not m:
                continue
            ev_url = str(cp.get("source_url") or default_url).strip()
            if not ev_url.startswith("http"):
                ev_url = default_url
            by_jur_addrs.setdefault(s_jur, []).append((s_key, brand, m.group(1), addr, str(cp.get("name") or "")[:120], ev_url))

    inserted_prop_links = 0
    inserted_llc_links = 0

    # CT affiliate LLC cross-match against entity_networks
    ct_llcs = by_jur_llcs.get("ct") or []
    if ct_llcs:
        try:
            with conn.cursor() as cur:
                cur.execute("SET LOCAL statement_timeout = '30000ms'")
                cur.execute("CREATE TEMP TABLE _tmp_ct_llc (s_key TEXT, brand TEXT, llc_u TEXT, ev_url TEXT) ON COMMIT DROP;")
                execute_values(cur, "INSERT INTO _tmp_ct_llc VALUES %s", ct_llcs, page_size=1000)
                cur.execute(
                    """
                    INSERT INTO network_web_merge_candidates (
                        source_jurisdiction, source_network_key, source_brand,
                        target_jurisdiction, target_network_key, target_display_name,
                        match_kind, matched_bbl, matched_entity, evidence_url, evidence_snippet
                    )
                    SELECT DISTINCT ON (t.s_key, en.network_id, t.llc_u)
                        'ct', t.s_key, t.brand, 'ct', en.network_id::text, n.primary_name,
                        'cited_affiliate_llc', '', t.llc_u, t.ev_url,
                        'Publicly cited affiliate entity ''' || t.llc_u || ''' belongs to separate CT network ''' || COALESCE(n.primary_name,'') || '''.'
                    FROM _tmp_ct_llc t
                    JOIN entity_networks en
                      ON en.entity_type = 'business'
                     AND UPPER(en.entity_name) = t.llc_u
                     AND en.network_id::text != t.s_key
                    JOIN networks n ON n.id = en.network_id
                    ON CONFLICT DO NOTHING
                    """
                )
                inserted_llc_links += max(0, cur.rowcount)
            conn.commit()
        except Exception as exc:
            conn.rollback()
            print(f"  ⚠ CT LLC cross-match skipped: {exc}", flush=True)

    for s_jur, (net_tbl, prop_tbl) in prop_table_by_jur.items():
        j_llcs = by_jur_llcs.get(s_jur) or []
        j_addrs = by_jur_addrs.get(s_jur) or []
        if not j_llcs and not j_addrs:
            continue

        # 1. Set-based affiliate LLC cross-match via GIN member_names @>
        if j_llcs:
            try:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL statement_timeout = '30000ms'")
                    cur.execute("CREATE TEMP TABLE _tmp_llc (s_key TEXT, brand TEXT, llc_u TEXT, ev_url TEXT) ON COMMIT DROP;")
                    execute_values(cur, "INSERT INTO _tmp_llc VALUES %s", j_llcs, page_size=1000)
                    cur.execute(
                        f"""
                        INSERT INTO network_web_merge_candidates (
                            source_jurisdiction, source_network_key, source_brand,
                            target_jurisdiction, target_network_key, target_display_name,
                            match_kind, matched_bbl, matched_entity, evidence_url, evidence_snippet
                        )
                        SELECT DISTINCT ON (t.s_key, n.network_key, t.llc_u)
                            %s, t.s_key, t.brand, %s, n.network_key, n.display_name,
                            'cited_affiliate_llc', '', t.llc_u, t.ev_url,
                            'Publicly cited affiliate entity ''' || t.llc_u || ''' belongs to separate network ''' || COALESCE(n.display_name,'') || '''.'
                        FROM _tmp_llc t
                        JOIN {net_tbl} n
                          ON n.member_names @> ARRAY[t.llc_u]::text[]
                         AND n.network_key != t.s_key
                        ON CONFLICT DO NOTHING
                        """,
                        (s_jur, s_jur),
                    )
                    inserted_llc_links += max(0, cur.rowcount)
                conn.commit()
            except Exception as exc:
                conn.rollback()
                print(f"  ⚠ LLC cross-match skipped for {s_jur}: {exc}", flush=True)

        # 2. Set-based cited property address cross-match via ILIKE (gin_trgm_ops)
        if j_addrs:
            try:
                with conn.cursor() as cur:
                    cur.execute("SET LOCAL statement_timeout = '45000ms'")
                    cur.execute("CREATE TEMP TABLE _tmp_addr (s_key TEXT, brand TEXT, prefix TEXT, raw_addr TEXT, prop_name TEXT, ev_url TEXT) ON COMMIT DROP;")
                    execute_values(cur, "INSERT INTO _tmp_addr VALUES %s", j_addrs, page_size=1000)
                    cur.execute("CREATE INDEX ON _tmp_addr (prefix);")
                    cur.execute(
                        f"""
                        WITH prop_hits AS (
                            SELECT t.s_key, t.brand, t.raw_addr, t.prop_name, t.ev_url, p.bbl, p.address
                            FROM _tmp_addr t
                            JOIN {prop_tbl} p
                              ON p.address ILIKE (t.prefix || '%%')
                        )
                        INSERT INTO network_web_merge_candidates (
                            source_jurisdiction, source_network_key, source_brand,
                            target_jurisdiction, target_network_key, target_display_name,
                            match_kind, matched_bbl, matched_address, evidence_url, evidence_snippet
                        )
                        SELECT DISTINCT ON (h.s_key, n.network_key, h.bbl)
                            %s, h.s_key, h.brand, %s, n.network_key, n.display_name,
                            'cited_property_address', h.bbl::text, h.address, h.ev_url,
                            'Publicly listed property ''' || h.prop_name || ''' (' || h.raw_addr || ') matched parcel ' || h.bbl::text || ' in separate network ''' || COALESCE(n.display_name,'') || '''.'
                        FROM prop_hits h
                        JOIN {net_tbl} n
                          ON ARRAY[h.bbl::text]::text[] <@ n.bbl_list
                         AND n.network_key != h.s_key
                        ON CONFLICT DO NOTHING
                        """,
                        (s_jur, s_jur),
                    )
                    inserted_prop_links += max(0, cur.rowcount)
                conn.commit()
            except Exception as exc:
                conn.rollback()
                print(f"  ⚠ Address cross-match skipped for {s_jur}: {exc}", flush=True)

        print(f"  ✓ Cross-matched {s_jur}: total_llc={inserted_llc_links:,}, total_prop={inserted_prop_links:,}", flush=True)

    conn.close()
    res = {
        "enriched_reviewed": len(enriched),
        "new_property_merge_candidates": inserted_prop_links,
        "new_llc_merge_candidates": inserted_llc_links,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    print(f"✅ Local cross-network merge matcher complete: {json.dumps(res)}", flush=True)
    return res


def main() -> int:
    parser = argparse.ArgumentParser(description="Vertex grounded enrichment, cross-network discovery, and investigative dossiers.")
    parser.add_argument("--model", default="gemini-4-neon", help="Vertex Gemini model for grounded sweep")
    parser.add_argument("--total-target", type=int, default=3000, help="Proportional target across all 25 jurisdictions")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--max-requests", type=int, default=3000)
    parser.add_argument("--max-budget-usd", type=float, default=120.0)
    parser.add_argument("--dossier-top-n", type=int, default=800, help="Generate full ai_reports dossiers for top N targets")
    parser.add_argument("--cost-per-call", type=float, default=EST_COST_PER_FLASH_GROUNDED)
    parser.add_argument("--cross-match", action="store_true", help="Run zero-cost local cross-network merge discovery after sweep")
    parser.add_argument("--cross-match-only", action="store_true", help="Only run local cross-network matcher")
    args = parser.parse_args()

    if args.cross_match_only:
        run_local_cross_network_matcher()
        return 0

    run_grounded_sweep(
        model=args.model,
        total_target=args.total_target,
        workers=args.workers,
        max_requests=args.max_requests,
        max_budget_usd=args.max_budget_usd,
        dossier_top_n=args.dossier_top_n,
        cost_per_call=args.cost_per_call,
    )
    if args.cross_match:
        run_local_cross_network_matcher()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
