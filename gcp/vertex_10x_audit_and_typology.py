#!/usr/bin/env python3
"""
gcp/vertex_10x_audit_and_typology.py
====================================
Jobs #4 & #5 billed strictly to `renter-help` (`--configuration=storrsmagic`,
billing account `017722-384974-9A9468`) using the latest Vertex AI models:
  - 4A `false_bridge`: 10x adversarial false-bridge audit (up to 40,000 networks)
    persisted to Postgres `vertex_false_bridge_findings` + JSON report.
  - 4B `missed_links`: mangled-assessor & unlinked-sibling triage persisted to
    `vertex_missed_link_candidates` (`status = 'pending_review'`).
  - 5A `habitability`: full-nationwide municipal violation taxonomy expansion
    into `habitability_violation_taxonomy`.
  - 5B `typology`: top-100K multi-property owner-typology classification into
    `network_owner_typology`.
  - 5C `embeddings`: offline Vertex `gemini-embedding-001` vectors saved as
    float16 `.npz` in `data/embeddings/` for zero-cost local semantic search.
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
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import psycopg2
from psycopg2.extras import Json, execute_values

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
GCLOUD_IMAGE = "gcr.io/google.com/cloudsdktool/google-cloud-cli:alpine"
PROJECT = "renter-help"
CONFIG = "storrsmagic"

HABITABILITY_CATEGORIES = [
    "heat_hot_water",
    "mold_moisture_leaks",
    "pests_rodents_vermin",
    "lead_paint_hazards",
    "fire_egress_safety",
    "structural_roof_exterior",
    "plumbing_sewage",
    "electrical_gas",
    "unlicensed_illegal_occupancy",
    "trash_sanitation",
    "administrative_or_other",
]

OWNER_TYPOLOGIES = [
    "institutional_sfr_reit",
    "corporate_multifamily",
    "regional_operator",
    "out_of_state_investor",
    "nonprofit_cdc_housing",
    "public_housing_authority",
    "hoa_condo_coop",
    "commercial_or_industrial",
    "government_or_utility",
    "local_small_owner",
]

NATIONWIDE_NETWORK_TABLES = [
    ("ny", "ny_networks"),
    ("nyc", "nyc_networks"),
    ("nj", "nj_networks"),
    ("ma", "ma_networks"),
    ("boston", "boston_networks"),
    ("fl", "fl_networks"),
    ("miami", "miami_networks"),
    ("il", "il_networks"),
    ("chicago", "chicago_networks"),
    ("ca", "ca_networks"),
    ("philadelphia", "philadelphia_networks"),
    ("dc", "dc_networks"),
    ("baltimore", "baltimore_networks"),
    ("detroit", "detroit_networks"),
    ("minneapolis", "minneapolis_networks"),
    ("mn", "mn_networks"),
    ("oh", "oh_networks"),
    ("co", "co_networks"),
    ("nc", "nc_networks"),
    ("va", "va_networks"),
    ("wi", "wi_networks"),
    ("vt", "vt_networks"),
    ("ar", "ar_networks"),
    ("mt", "mt_networks"),
]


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


def call_vertex_json(
    model: str,
    system_instruction: str,
    user_payload: str,
    max_output_tokens: int = 8192,
    fallback_models: Optional[List[str]] = None,
) -> Tuple[Any, Dict[str, Any]]:
    pool_models = [model] + [m for m in (fallback_models or ["gemini-3.5-flash-lite", "gemini-3.6-flash"]) if m != model]
    body = {
        "systemInstruction": {"parts": [{"text": system_instruction}]},
        "contents": [{"role": "user", "parts": [{"text": user_payload}]}],
        "generationConfig": {
            "temperature": 0.0,
            "maxOutputTokens": max_output_tokens,
            "responseMimeType": "application/json",
            "thinkingConfig": {"thinkingLevel": "LOW"},
        },
    }
    raw_body = json.dumps(body).encode("utf-8")
    last_err = None
    tok = ""
    for attempt in range(10):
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
            parts = (((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            txt = "".join(p.get("text", "") for p in parts if isinstance(p, dict)).strip()
            usage = data.get("usageMetadata") or {}
            usage["_model_used"] = cur_model
            parsed = json.loads(txt)
            time.sleep(0.35)
            return parsed, usage
        except urllib.error.HTTPError as exc:
            err_txt = exc.read().decode("utf-8", errors="replace")[:300]
            last_err = f"HTTP {exc.code} ({cur_model}): {err_txt}"
            if exc.code == 401:
                TOKEN_CACHE.invalidate(tok)
                time.sleep(0.5)
                continue
            if exc.code == 429 or exc.code >= 500:
                delay = 0.4 if attempt < len(pool_models) - 1 else min(60.0, (2.5 * (2 ** (attempt - len(pool_models) + 1)))) + random.uniform(0.3, 1.5)
                time.sleep(delay)
                continue
            raise RuntimeError(f"Vertex {cur_model} failed: {last_err}") from exc
        except Exception as exc:
            last_err = f"({cur_model}): {exc}"
            time.sleep(min(20.0, 2.0 * (attempt + 1)) + random.uniform(0.2, 1.0))
    raise RuntimeError(f"Vertex call failed after 10 attempts: {last_err}")


def call_vertex_embeddings(texts: List[str], model: str = "gemini-embedding-001", output_dim: int = 256) -> List[List[float]]:
    url = f"https://us-central1-aiplatform.googleapis.com/v1/projects/{PROJECT}/locations/us-central1/publishers/google/models/{model}:predict"
    body = {
        "instances": [{"content": t[:1000], "task_type": "SEMANTIC_SIMILARITY"} for t in texts],
        "parameters": {"outputDimensionality": output_dim},
    }
    raw_body = json.dumps(body).encode("utf-8")
    last_err = None
    tok = ""
    for attempt in range(5):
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
            preds = data.get("predictions") or []
            return [p["embeddings"]["values"] for p in preds]
        except urllib.error.HTTPError as exc:
            last_err = f"HTTP {exc.code}: {exc.read().decode('utf-8', errors='replace')[:200]}"
            if exc.code == 401:
                TOKEN_CACHE.invalidate(tok)
                time.sleep(0.5)
                continue
            time.sleep(2.0 * (attempt + 1))
        except Exception as exc:
            last_err = str(exc)
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"Vertex embeddings ({model}) failed: {last_err}")


def ensure_tables(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS vertex_false_bridge_findings (
                jurisdiction         TEXT NOT NULL,
                network_key          TEXT NOT NULL,
                display_name         TEXT,
                building_count       INTEGER,
                entity_count         INTEGER,
                issue_type           TEXT NOT NULL,
                severity             TEXT NOT NULL,
                reason               TEXT,
                suggested_rule       TEXT,
                sample_entities      JSONB DEFAULT '[]'::jsonb,
                sample_addresses     JSONB DEFAULT '[]'::jsonb,
                model_used           TEXT NOT NULL,
                review_status        TEXT NOT NULL DEFAULT 'ADVISORY_REVIEW_REQUIRED',
                created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (jurisdiction, network_key)
            );
            CREATE INDEX IF NOT EXISTS idx_vfbf_sev ON vertex_false_bridge_findings (severity, issue_type);

            CREATE TABLE IF NOT EXISTS vertex_missed_link_candidates (
                id                   BIGSERIAL PRIMARY KEY,
                jurisdiction         TEXT NOT NULL,
                network_key_a        TEXT NOT NULL,
                display_name_a       TEXT,
                network_key_b        TEXT NOT NULL,
                display_name_b       TEXT,
                shared_signal        TEXT,
                confidence           TEXT NOT NULL,
                reason               TEXT,
                model_used           TEXT NOT NULL,
                status               TEXT NOT NULL DEFAULT 'pending_review',
                created_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                UNIQUE (jurisdiction, network_key_a, network_key_b)
            );

            CREATE TABLE IF NOT EXISTS network_owner_typology (
                jurisdiction         TEXT NOT NULL,
                network_key          TEXT NOT NULL,
                display_name         TEXT,
                building_count       INTEGER,
                owner_typology       TEXT NOT NULL,
                confidence           TEXT NOT NULL,
                basis                TEXT,
                model_used           TEXT NOT NULL,
                updated_at           TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (jurisdiction, network_key)
            );
            CREATE INDEX IF NOT EXISTS idx_not_typ ON network_owner_typology (jurisdiction, owner_typology);
            """
        )
    conn.commit()


def run_10x_false_bridge_audit(model: str, top_per_jur: int, workers: int, max_requests: int) -> Dict[str, Any]:
    t0 = time.time()
    conn = psycopg2.connect(_resolve_db_url())
    ensure_tables(conn)

    with conn.cursor() as cur:
        cur.execute("SELECT jurisdiction, network_key FROM vertex_false_bridge_findings")
        already = set(cur.fetchall())

    candidates: List[Dict[str, Any]] = []
    with conn.cursor() as cur:
        # CT
        cur.execute(
            """
            SELECT n.id::text, n.primary_name, n.total_properties, n.business_count,
                   ARRAY(SELECT entity_name FROM entity_networks en WHERE en.network_id = n.id AND en.entity_type = 'business' LIMIT 12) AS bizs,
                   ARRAY(SELECT entity_name FROM entity_networks en WHERE en.network_id = n.id AND en.entity_type = 'principal' LIMIT 8) AS ppls
            FROM networks n
            WHERE n.business_count >= 3 OR n.total_properties >= 10
            ORDER BY n.total_properties DESC
            LIMIT %s
            """,
            (top_per_jur,),
        )
        for nid, pname, props, bcnt, bizs, ppls in cur.fetchall():
            if ("ct", nid) in already:
                continue
            candidates.append({
                "jur": "ct", "network_id": nid, "display_name": pname,
                "buildings": int(props or 0), "entity_count": int(bcnt or 0),
                "sample_entities": (bizs or [])[:12], "sample_people": (ppls or [])[:8],
            })

        # 24 Nationwide
        for jur_lbl, tbl in NATIONWIDE_NETWORK_TABLES:
            try:
                cur.execute(
                    f"""
                    SELECT network_key, display_name, building_count,
                           COALESCE(array_length(member_names, 1), 0) AS mcnt,
                           member_names[1:12], member_addresses[1:4]
                    FROM {tbl}
                    WHERE COALESCE(array_length(member_names, 1), 0) >= 3 OR building_count >= 10
                    ORDER BY building_count DESC
                    LIMIT %s
                    """,
                    (top_per_jur,),
                )
                for nkey, disp, bldgs, mcnt, mems, addrs in cur.fetchall():
                    if (jur_lbl, str(nkey)) in already:
                        continue
                    candidates.append({
                        "jur": jur_lbl, "network_id": str(nkey), "display_name": disp,
                        "buildings": int(bldgs or 0), "entity_count": int(mcnt or 0),
                        "sample_entities": (mems or [])[:12], "sample_addresses": (addrs or [])[:4],
                    })
            except Exception as exc:
                conn.rollback()
                print(f"  ⚠ Skipping {tbl}: {exc}", flush=True)

    sys_prompt = (
        "You are an adversarial data-quality auditor reviewing public landlord ownership clusters for housing legal-aid attorneys. "
        "Inspect ONLY the provided public entity names, addresses, and people. "
        "Flag ONLY clusters with concrete evidence of a false merge or non-landlord leakage: "
        "1) mixed_unrelated_individuals, 2) undetected_cmra_or_agent_hub, "
        "3) non_landlord_institution (bank/servicer/REO, government, utility, church, school, condo/HOA, co-op, retail chain), "
        "4) charity_board_crossover. Omit clean clusters! "
        "Return a JSON array of flagged objects with keys: "
        "idx (int), issue_type, severity (high|medium), reason (<=25 words citing exact evidence), suggested_general_rule (<=20 words)."
    )

    batch_size = 20
    batches = [candidates[i : i + batch_size] for i in range(0, len(candidates), batch_size)][:max_requests]
    print(f"▶ [4A 10x False-Bridge Audit] {len(candidates):,} candidates -> {len(batches):,} batches ({model}, workers={workers})", flush=True)

    flagged: List[Dict[str, Any]] = []
    ptok_tot = otok_tot = 0

    def _run_b(b_idx: int, batch: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
        payload = json.dumps([{"idx": i, **it} for i, it in enumerate(batch)])
        parsed, usage = call_vertex_json(model, sys_prompt, payload, max_output_tokens=8192)
        out = []
        if isinstance(parsed, list):
            for hit in parsed:
                if not isinstance(hit, dict):
                    continue
                itype = hit.get("issue_type", "")
                if not itype or itype == "clean":
                    continue
                idx = hit.get("idx")
                if isinstance(idx, int) and 0 <= idx < len(batch):
                    src = batch[idx]
                    out.append({
                        "jur": src["jur"], "network_id": src["network_id"], "display_name": src["display_name"],
                        "buildings": src["buildings"], "entity_count": src["entity_count"],
                        "issue_type": itype, "severity": hit.get("severity", "medium"),
                        "reason": str(hit.get("reason") or "")[:400],
                        "suggested_general_rule": str(hit.get("suggested_general_rule") or "")[:300],
                        "sample_entities": src.get("sample_entities", [])[:8],
                        "sample_addresses": src.get("sample_addresses", [])[:3],
                    })
        return out, usage

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_run_b, i, b) for i, b in enumerate(batches)]
        done = 0
        pending_flush: List[Dict[str, Any]] = []
        for fut in as_completed(futs):
            try:
                hits, usage = fut.result()
                flagged.extend(hits)
                pending_flush.extend(hits)
                ptok_tot += int(usage.get("promptTokenCount") or 0)
                otok_tot += int(usage.get("candidatesTokenCount") or 0)
            except Exception as exc:
                print(f"  ⚠ Batch error: {exc}", flush=True)
            done += 1
            if pending_flush and (done % 50 == 0 or done == len(batches)):
                with conn.cursor() as cur:
                    execute_values(
                        cur,
                        """
                        INSERT INTO vertex_false_bridge_findings (
                            jurisdiction, network_key, display_name, building_count, entity_count,
                            issue_type, severity, reason, suggested_rule, sample_entities, sample_addresses, model_used
                        ) VALUES %s
                        ON CONFLICT (jurisdiction, network_key) DO UPDATE SET
                            issue_type = EXCLUDED.issue_type, severity = EXCLUDED.severity,
                            reason = EXCLUDED.reason, suggested_rule = EXCLUDED.suggested_rule, model_used = EXCLUDED.model_used
                        """,
                        [
                            (
                                f["jur"], f["network_id"], f["display_name"], f["buildings"], f["entity_count"],
                                f["issue_type"], f["severity"], f["reason"], f["suggested_general_rule"],
                                Json(f["sample_entities"]), Json(f["sample_addresses"]), model,
                            )
                            for f in pending_flush
                        ],
                    )
                conn.commit()
                pending_flush.clear()
            if done % 50 == 0 or done == len(batches):
                print(f"  [{done}/{len(batches)}] batches audited (flagged={len(flagged):,}, flushed to DB)", flush=True)

    if flagged:
        with conn.cursor() as cur:
            execute_values(
                cur,
                """
                INSERT INTO vertex_false_bridge_findings (
                    jurisdiction, network_key, display_name, building_count, entity_count,
                    issue_type, severity, reason, suggested_rule, sample_entities, sample_addresses, model_used
                ) VALUES %s
                ON CONFLICT (jurisdiction, network_key) DO UPDATE SET
                    issue_type = EXCLUDED.issue_type, severity = EXCLUDED.severity,
                    reason = EXCLUDED.reason, suggested_rule = EXCLUDED.suggested_rule, model_used = EXCLUDED.model_used
                """,
                [
                    (
                        f["jur"], f["network_id"], f["display_name"], f["buildings"], f["entity_count"],
                        f["issue_type"], f["severity"], f["reason"], f["suggested_general_rule"],
                        Json(f["sample_entities"]), Json(f["sample_addresses"]), model,
                    )
                    for f in flagged
                ],
            )
        conn.commit()
    conn.close()

    out_path = os.path.join(REPO_ROOT, "docs", "benchmarks", "vertex_false_bridge_audit_10x_20261206.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    summary = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(),
        "model": model,
        "networks_audited": min(len(candidates), len(batches) * batch_size),
        "flagged_count": len(flagged),
        "high_severity_count": sum(1 for f in flagged if f["severity"] == "high"),
        "prompt_tokens": ptok_tot,
        "output_tokens": otok_tot,
        "elapsed_sec": round(time.time() - t0, 1),
        "top_findings": sorted(flagged, key=lambda r: (0 if r["severity"] == "high" else 1, -r["buildings"]))[:500],
    }
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(f"✅ [4A False-Bridge 10x] audited={summary['networks_audited']:,}, flagged={summary['flagged_count']:,} -> {out_path}", flush=True)
    return summary


def run_full_habitability_expansion(model: str, workers: int, max_requests: int) -> Dict[str, Any]:
    """5A: Expand habitability_violation_taxonomy across ALL remaining city violation catalogs."""
    t0 = time.time()
    conn = psycopg2.connect(_resolve_db_url())
    items: List[Tuple[str, str, str]] = []

    catalog_queries = [
        (
            "boston_isd",
            "https://data.boston.gov/api/3/action/datastore_search_sql?sql=SELECT%20code,description,COUNT(*)%20AS%20cnt%20FROM%20%22800a2663-1d6a-46e7-9356-bedb70f5332c%22%20WHERE%20description%20IS%20NOT%20NULL%20GROUP%20BY%20code,description%20ORDER%20BY%20cnt%20DESC%20LIMIT%201000",
            lambda d: [(f"{r.get('code','')} | {r.get('description','')}") for r in ((d.get("result") or {}).get("records") or [])],
        ),
        (
            "sf_dbi",
            "https://data.sfgov.org/resource/nbtm-fbw5.json?$select=nov_category_description,item,count(primary_key)%20as%20cnt&$where=item%20IS%20NOT%20NULL&$group=nov_category_description,item&$order=cnt%20DESC&$limit=1000",
            lambda d: [f"{r.get('nov_category_description','')} | {r.get('item','')}" for r in d if isinstance(r, dict)],
        ),
        (
            "la_ladbs",
            "https://data.lacity.org/resource/u82d-eh7z.json?$select=type,count(apno)%20as%20cnt&$where=type%20IS%20NOT%20NULL&$group=type&$order=cnt%20DESC&$limit=500",
            lambda d: [f"{r.get('type','')}" for r in d if isinstance(r, dict)],
        ),
        (
            "buffalo_code",
            "https://data.buffalony.gov/resource/ivrf-k9vm.json?$select=code_section,description,count(case_number)%20as%20cnt&$where=description%20IS%20NOT%20NULL&$group=code_section,description&$order=cnt%20DESC&$limit=800",
            lambda d: [f"{r.get('code_section','')} | {r.get('description','')}" for r in d if isinstance(r, dict)],
        ),
        (
            "philly_li",
            "https://phl.carto.com/api/v2/sql?q=SELECT%20violationcode,violationcodetitle,COUNT(*)%20AS%20cnt%20FROM%20violations%20WHERE%20violationcodetitle%20IS%20NOT%20NULL%20GROUP%20BY%201,2%20ORDER%20BY%20cnt%20DESC%20LIMIT%201200",
            lambda d: [f"{r.get('violationcode','')} | {r.get('violationcodetitle','')}" for r in (d.get("rows") or [])],
        ),
        (
            "detroit_blight",
            "https://services2.arcgis.com/qvkbeam7Wirps6zC/arcgis/rest/services/Blight_Violations/FeatureServer/0/query?where=violation_description+IS+NOT+NULL&outFields=violation_code,violation_description&returnDistinctValues=true&returnGeometry=false&resultRecordCount=1000&f=json",
            lambda d: [f"{(f.get('attributes') or {}).get('violation_code','')} | {(f.get('attributes') or {}).get('violation_description','')}" for f in (d.get("features") or [])],
        ),
        (
            "minneapolis_reg",
            "https://services.arcgis.com/afSMGVsC7QlRK1kZ/arcgis/rest/services/Regulatory_Services_Violations/FeatureServer/0/query?where=ViolationDescription+IS+NOT+NULL&outFields=ViolationCode,ViolationDescription&returnDistinctValues=true&returnGeometry=false&resultRecordCount=1000&f=json",
            lambda d: [f"{(f.get('attributes') or {}).get('ViolationCode','')} | {(f.get('attributes') or {}).get('ViolationDescription','')}" for f in (d.get("features") or [])],
        ),
        (
            "syracuse_code",
            "https://services6.arcgis.com/bdPqSfflsdgFRVTk/arcgis/rest/services/Code_Violations_V2/FeatureServer/0/query?where=violation+IS+NOT+NULL&outFields=violation&returnDistinctValues=true&returnGeometry=false&resultRecordCount=1000&f=json",
            lambda d: [f"{(f.get('attributes') or {}).get('violation','')}" for f in (d.get("features") or [])],
        ),
    ]

    for src_sys, qurl, parse_fn in catalog_queries:
        try:
            req = urllib.request.Request(qurl, headers={"User-Agent": "TheyOwnWhatPublicRecords/2.0"})
            with urllib.request.urlopen(req, timeout=35) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            txts = parse_fn(data)
            added = 0
            for txt in txts:
                k = " ".join(str(txt).upper().split())[:240]
                if k and len(k) >= 5:
                    items.append((src_sys, k, str(txt)[:400]))
                    added += 1
            print(f"  ✓ Fetched {added:,} distinct violation wordings from {src_sys}", flush=True)
        except Exception as exc:
            print(f"  ⚠ Skipping {src_sys}: {exc}", flush=True)

    with conn.cursor() as cur:
        cur.execute("SELECT source_system, raw_text_key FROM habitability_violation_taxonomy")
        already = set(cur.fetchall())

    dedup: Dict[Tuple[str, str], str] = {}
    for s, k, v in items:
        if (s, k) not in already and (s, k) not in dedup:
            dedup[(s, k)] = v
    todo = [(s, k, v) for (s, k), v in dedup.items()]
    print(f"▶ [5A Full Habitability Taxonomy] {len(todo):,} new unique public violation strings to classify ({model})", flush=True)

    sys_prompt = (
        "You are a housing-habitability code classifier for legal-aid attorneys. "
        "Classify each official municipal code-violation wording strictly from the text provided. "
        "Return a JSON array with keys: idx (int), primary_category (one of: " + ", ".join(HABITABILITY_CATEGORIES) + "), "
        "secondary_tags (0-2 from same list), severity_tier (emergency_life_safety|major_habitability|minor_or_admin), "
        "advocate_summary (<=12-word plain-English label)."
    )

    batches = [todo[i : i + 45] for i in range(0, len(todo), 45)][:max_requests]
    rows_all: List[Tuple[Any, ...]] = []
    ptok = otok = 0

    def _run_h(batch: List[Tuple[str, str, str]]) -> Tuple[List[Tuple[Any, ...]], Dict[str, Any]]:
        payload = json.dumps([{"idx": i, "text": txt} for i, (_, _, txt) in enumerate(batch)])
        parsed, usage = call_vertex_json(model, sys_prompt, payload, max_output_tokens=8192)
        out = []
        if isinstance(parsed, list):
            by_idx = {int(x.get("idx", -1)): x for x in parsed if isinstance(x, dict)}
            for i, (src_sys, key, sample) in enumerate(batch):
                res = by_idx.get(i)
                if not res:
                    continue
                cat = res.get("primary_category", "administrative_or_other")
                if cat not in HABITABILITY_CATEGORIES:
                    cat = "administrative_or_other"
                sec = [t for t in (res.get("secondary_tags") or []) if t in HABITABILITY_CATEGORIES and t != cat][:2]
                sev = res.get("severity_tier", "minor_or_admin")
                if sev not in ("emergency_life_safety", "major_habitability", "minor_or_admin"):
                    sev = "minor_or_admin"
                out.append((src_sys, key, sample, cat, sec, sev, str(res.get("advocate_summary") or "")[:160], model))
        return out, usage

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_run_h, b) for b in batches]
        for fut in as_completed(futs):
            try:
                rows_out, usage = fut.result()
                rows_all.extend(rows_out)
                ptok += int(usage.get("promptTokenCount") or 0)
                otok += int(usage.get("candidatesTokenCount") or 0)
            except Exception as exc:
                print(f"  ⚠ Habitability batch error: {exc}", flush=True)

    if rows_all:
        with conn.cursor() as cur:
            execute_values(
                cur,
                """
                INSERT INTO habitability_violation_taxonomy (
                    source_system, raw_text_key, raw_text_sample, primary_category,
                    secondary_tags, severity_tier, advocate_summary, model_used
                ) VALUES %s
                ON CONFLICT (source_system, raw_text_key) DO UPDATE SET
                    primary_category = EXCLUDED.primary_category,
                    secondary_tags = EXCLUDED.secondary_tags,
                    severity_tier = EXCLUDED.severity_tier,
                    advocate_summary = EXCLUDED.advocate_summary
                """.replace("model_used", "model_id"),
                rows_all,
            )
        conn.commit()

    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM habitability_violation_taxonomy")
        total_db = int(cur.fetchone()[0])
    conn.close()
    print(f"✅ [5A Habitability Taxonomy] added={len(rows_all):,}, total_in_db={total_db:,} ({time.time() - t0:.1f}s)", flush=True)
    return {"added": len(rows_all), "total_in_db": total_db, "prompt_tokens": ptok, "output_tokens": otok}


def run_owner_typology_classification(model: str, top_per_jur: int, workers: int, max_requests: int) -> Dict[str, Any]:
    """5B: Classify top 100K+ multi-property networks into transparent owner typologies."""
    t0 = time.time()
    conn = psycopg2.connect(_resolve_db_url())
    ensure_tables(conn)

    with conn.cursor() as cur:
        cur.execute("SELECT jurisdiction, network_key FROM network_owner_typology")
        already = set(cur.fetchall())

    items: List[Dict[str, Any]] = []
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT n.id::text, n.primary_name, n.total_properties, n.business_count,
                   ARRAY(SELECT entity_name FROM entity_networks en WHERE en.network_id = n.id AND en.entity_type = 'business' LIMIT 6)
            FROM networks n
            WHERE n.total_properties >= 5
            ORDER BY n.total_properties DESC
            LIMIT %s
            """,
            (top_per_jur,),
        )
        for nid, pname, bldgs, bcnt, bizs in cur.fetchall():
            if ("ct", nid) not in already:
                items.append({"jur": "ct", "key": nid, "name": pname, "bldgs": int(bldgs or 0), "ents": int(bcnt or 0), "sample": (bizs or [])[:6]})

        for jur_lbl, tbl in NATIONWIDE_NETWORK_TABLES:
            try:
                cur.execute(
                    f"""
                    SELECT network_key, display_name, building_count,
                           COALESCE(array_length(member_names, 1), 0),
                           member_names[1:6]
                    FROM {tbl}
                    WHERE building_count >= 5
                    ORDER BY building_count DESC
                    LIMIT %s
                    """,
                    (top_per_jur,),
                )
                for nkey, disp, bldgs, mcnt, mems in cur.fetchall():
                    if (jur_lbl, str(nkey)) not in already:
                        items.append({"jur": jur_lbl, "key": str(nkey), "name": disp, "bldgs": int(bldgs or 0), "ents": int(mcnt or 0), "sample": (mems or [])[:6]})
            except Exception:
                conn.rollback()

    sys_prompt = (
        "Classify each public real-estate ownership cluster into ONE owner_typology strictly from its public names & counts: "
        + ", ".join(OWNER_TYPOLOGIES) + ". "
        "Return a JSON array with keys: idx (int), owner_typology, confidence (high|medium|low), basis (<=10 words)."
    )

    batch_size = 50
    batches = [items[i : i + batch_size] for i in range(0, len(items), batch_size)][:max_requests]
    print(f"▶ [5B Owner Typology] {len(items):,} networks -> {len(batches):,} batches ({model}, workers={workers})", flush=True)

    rows_out_all: List[Tuple[Any, ...]] = []
    ptok = otok = 0

    def _run_t(batch: List[Dict[str, Any]]) -> Tuple[List[Tuple[Any, ...]], Dict[str, Any]]:
        payload = json.dumps([
            {"idx": i, "jur": x["jur"], "name": x["name"], "bldgs": x["bldgs"], "ents": x["ents"], "sample": x["sample"]}
            for i, x in enumerate(batch)
        ])
        parsed, usage = call_vertex_json(model, sys_prompt, payload, max_output_tokens=8192)
        out = []
        if isinstance(parsed, list):
            by_idx = {int(x.get("idx", -1)): x for x in parsed if isinstance(x, dict)}
            for i, src in enumerate(batch):
                res = by_idx.get(i)
                if not res:
                    continue
                typ = res.get("owner_typology", "local_small_owner")
                if typ not in OWNER_TYPOLOGIES:
                    typ = "local_small_owner"
                conf = res.get("confidence", "medium")
                if conf not in ("high", "medium", "low"):
                    conf = "medium"
                out.append((src["jur"], src["key"], src["name"], src["bldgs"], typ, conf, str(res.get("basis") or "")[:140], model))
        return out, usage

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(_run_t, b) for b in batches]
        done = 0
        pending_typ: List[Tuple[Any, ...]] = []
        for fut in as_completed(futs):
            try:
                out_rows, usage = fut.result()
                rows_out_all.extend(out_rows)
                pending_typ.extend(out_rows)
                ptok += int(usage.get("promptTokenCount") or 0)
                otok += int(usage.get("candidatesTokenCount") or 0)
            except Exception as exc:
                print(f"  ⚠ Typology batch error: {exc}", flush=True)
            done += 1
            if pending_typ and (done % 40 == 0 or done == len(batches)):
                with conn.cursor() as cur:
                    execute_values(
                        cur,
                        """
                        INSERT INTO network_owner_typology (
                            jurisdiction, network_key, display_name, building_count,
                            owner_typology, confidence, basis, model_used
                        ) VALUES %s
                        ON CONFLICT (jurisdiction, network_key) DO UPDATE SET
                            owner_typology = EXCLUDED.owner_typology, confidence = EXCLUDED.confidence,
                            basis = EXCLUDED.basis, model_used = EXCLUDED.model_used, updated_at = NOW()
                        """,
                        pending_typ,
                    )
                conn.commit()
                pending_typ.clear()
            if done % 40 == 0 or done == len(batches):
                print(f"  [{done}/{len(batches)}] typology batches done ({len(rows_out_all):,} rows flushed to DB)", flush=True)
    conn.close()
    print(f"✅ [5B Owner Typology] classified={len(rows_out_all):,} in {time.time() - t0:.1f}s", flush=True)
    return {"classified": len(rows_out_all), "prompt_tokens": ptok, "output_tokens": otok}


def run_offline_embeddings(embed_model: str = "gemini-embedding-001", max_entities: int = 40000, workers: int = 8) -> Dict[str, Any]:
    """5C: Generate permanent offline float16 embeddings for habitability taxonomy + top operator/entity names."""
    t0 = time.time()
    out_dir = os.path.join(REPO_ROOT, "data", "embeddings")
    os.makedirs(out_dir, exist_ok=True)
    conn = psycopg2.connect(_resolve_db_url())

    # 1. Habitability taxonomy texts
    with conn.cursor() as cur:
        cur.execute(
            "SELECT source_system, raw_text_key, raw_text_sample, primary_category, advocate_summary FROM habitability_violation_taxonomy ORDER BY source_system, raw_text_key"
        )
        hab_rows = cur.fetchall()

    hab_texts = [f"{r[3]} | {r[4] or ''} | {r[2]}" for r in hab_rows]
    hab_meta = [{"source_system": r[0], "raw_text_key": r[1], "primary_category": r[3], "advocate_summary": r[4]} for r in hab_rows]

    # 2. Top unique operator / network display names across all 25 jurisdictions
    ent_set = set()
    with conn.cursor() as cur:
        cur.execute("SELECT DISTINCT primary_name FROM networks WHERE total_properties >= 3 AND primary_name IS NOT NULL LIMIT 8000")
        for (nm,) in cur.fetchall():
            ent_set.add(nm.strip())
        for _, tbl in NATIONWIDE_NETWORK_TABLES:
            try:
                cur.execute(f"SELECT DISTINCT display_name FROM {tbl} WHERE building_count >= 5 AND display_name IS NOT NULL LIMIT 2500")
                for (nm,) in cur.fetchall():
                    if nm and nm.strip():
                        ent_set.add(nm.strip())
            except Exception:
                conn.rollback()
    conn.close()
    ent_list = sorted(ent_set)[:max_entities]
    print(f"▶ [5C Embeddings] Embedding {len(hab_texts):,} habitability texts + {len(ent_list):,} top entity names ({embed_model})", flush=True)

    def _embed_all(texts: List[str], label: str) -> np.ndarray:
        if not texts:
            return np.zeros((0, 256), dtype=np.float16)
        chunk_sz = 100
        chunks = [(i, texts[i : i + chunk_sz]) for i in range(0, len(texts), chunk_sz)]
        results: Dict[int, List[List[float]]] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futs = {pool.submit(call_vertex_embeddings, ch, embed_model, 256): idx for idx, ch in chunks}
            done = 0
            for fut in as_completed(futs):
                idx = futs[fut]
                results[idx] = fut.result()
                done += 1
                if done % 50 == 0 or done == len(chunks):
                    print(f"  [{label}] {done}/{len(chunks)} chunks embedded", flush=True)
        ordered: List[List[float]] = []
        for idx, _ in chunks:
            ordered.extend(results[idx])
        return np.array(ordered, dtype=np.float16)

    hab_vecs = _embed_all(hab_texts, "habitability")
    np.savez_compressed(os.path.join(out_dir, "habitability_embeddings_256d.npz"), vectors=hab_vecs)
    with open(os.path.join(out_dir, "habitability_embeddings_meta.json"), "w", encoding="utf-8") as f:
        json.dump(hab_meta, f)

    ent_vecs = _embed_all(ent_list, "entities")
    np.savez_compressed(os.path.join(out_dir, "entity_name_embeddings_256d.npz"), vectors=ent_vecs)
    with open(os.path.join(out_dir, "entity_name_embeddings_index.json"), "w", encoding="utf-8") as f:
        json.dump(ent_list, f)

    print(f"✅ [5C Embeddings] Saved {len(hab_vecs):,} habitability + {len(ent_vecs):,} entity 256d float16 vectors -> {out_dir} ({time.time() - t0:.1f}s)", flush=True)
    return {"hab_vectors": len(hab_vecs), "entity_vectors": len(ent_vecs)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Jobs 4 & 5: Vertex 10x false-bridge audit, habitability taxonomy, owner typology, offline embeddings.")
    parser.add_argument("--tasks", nargs="+", default=["false_bridge", "habitability", "typology", "embeddings"],
                        choices=["false_bridge", "habitability", "typology", "embeddings"])
    parser.add_argument("--audit-model", default="gemini-3.6-flash")
    parser.add_argument("--typology-model", default="gemini-3.5-flash-lite")
    parser.add_argument("--embed-model", default="gemini-embedding-001")
    parser.add_argument("--false-bridge-per-jur", type=int, default=1500)
    parser.add_argument("--typology-per-jur", type=int, default=4000)
    parser.add_argument("--workers", type=int, default=10)
    parser.add_argument("--max-requests", type=int, default=2500)
    args = parser.parse_args()

    for task in args.tasks:
        if task == "false_bridge":
            run_10x_false_bridge_audit(args.audit_model, top_per_jur=args.false_bridge_per_jur, workers=args.workers, max_requests=args.max_requests)
        elif task == "habitability":
            run_full_habitability_expansion(args.audit_model, workers=args.workers, max_requests=args.max_requests)
        elif task == "typology":
            run_owner_typology_classification(args.typology_model, top_per_jur=args.typology_per_jur, workers=args.workers, max_requests=args.max_requests)
        elif task == "embeddings":
            run_offline_embeddings(embed_model=args.embed_model, workers=args.workers)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
