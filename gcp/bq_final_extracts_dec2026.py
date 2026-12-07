#!/usr/bin/env python3
"""
gcp/bq_final_extracts_dec2026.py
================================
Final high-value BigQuery extracts billed strictly to `renter-help`
(`--configuration=storrsmagic`, billing account `017722-384974-9A9468`)
before `theyownwhat:opencorporates_20261117` expires Dec 8-10, 2026.

Creates a 5-day auto-expiring scratch dataset `renter-help:oc_final_tmp`,
runs 4 permanent analytical extracts, exports compact `.csv.gz` shards via
`gs://renter-help-staging-20261119/bq_final/` (14-day bucket auto-delete),
downloads them to `data/opencorporates/bq_final_20261206/`, and optionally
loads them into local PostgreSQL (`--load-db`).
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List

import psycopg2

csv.field_size_limit(10_000_000)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT_DIR = os.path.join(REPO_ROOT, "data", "opencorporates", "bq_final_20261206")
GCLOUD_IMAGE = "gcr.io/google.com/cloudsdktool/google-cloud-cli:alpine"
PROJECT = "renter-help"
CONFIG = "storrsmagic"
BUCKET = "renter-help-staging-20261119"
SCRATCH_DS = "oc_final_tmp"
SRC_DS = "theyownwhat.opencorporates_20261117"

ACTIVE_STATES = [
    "us_ar", "us_ca", "us_co", "us_ct", "us_dc", "us_fl", "us_il", "us_ma",
    "us_md", "us_mi", "us_mn", "us_mt", "us_nc", "us_nj", "us_ny", "us_oh",
    "us_pa", "us_va", "us_vt", "us_wi",
    # Bonus expansion states (Job #6)
    "us_ga", "us_tx", "us_az", "us_wa",
]


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@127.0.0.1:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


def _get_token() -> str:
    cmd = [
        "docker", "run", "--rm",
        "-e", "CLOUDSDK_METRICS_REQUEST_ATTRIBUTION=agent-skills/1.0 (skill:gcloud)",
        "-v", f"{os.path.expanduser('~/.config/gcloud')}:/root/.config/gcloud",
        GCLOUD_IMAGE,
        "gcloud", "auth", "print-access-token", f"--configuration={CONFIG}", "--quiet",
    ]
    return subprocess.check_output(cmd, text=True).strip()


def _bq_req(token: str, method: str, path: str, body: Dict[str, Any] | None = None) -> Dict[str, Any]:
    url = f"https://bigquery.googleapis.com/bigquery/v2/{path.lstrip('/')}"
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"BQ {method} {path} -> HTTP {exc.code}: {err_body[:600]}") from exc


def _ensure_scratch_dataset(token: str) -> None:
    five_days_ms = str(5 * 24 * 3600 * 1000)
    try:
        _bq_req(token, "GET", f"projects/{PROJECT}/datasets/{SCRATCH_DS}")
        print(f"✓ Scratch dataset {PROJECT}:{SCRATCH_DS} already exists.", flush=True)
        return
    except RuntimeError:
        pass
    _bq_req(
        token,
        "POST",
        f"projects/{PROJECT}/datasets",
        {
            "datasetReference": {"projectId": PROJECT, "datasetId": SCRATCH_DS},
            "location": "US",
            "defaultTableExpirationMs": five_days_ms,
            "description": "5-day auto-expiring scratch dataset for final pre-expiry OpenCorporates extracts",
        },
    )
    print(f"✓ Created 5-day-TTL scratch dataset {PROJECT}:{SCRATCH_DS} (US).", flush=True)


def _wait_bq_job(token: str, job_id: str, location: str = "US") -> Dict[str, Any]:
    while True:
        res = _bq_req(token, "GET", f"projects/{PROJECT}/jobs/{job_id}?location={location}")
        state = (res.get("status") or {}).get("state")
        if state == "DONE":
            err = (res.get("status") or {}).get("errorResult")
            if err:
                raise RuntimeError(f"BQ job {job_id} failed: {err}")
            return res
        time.sleep(2.5)


def _run_query_to_table(token: str, dest_table: str, sql: str) -> float:
    t0 = time.time()
    print(f"▶ [BQ Query] Building {PROJECT}.{SCRATCH_DS}.{dest_table} ...", flush=True)
    job = _bq_req(
        token,
        "POST",
        f"projects/{PROJECT}/jobs",
        {
            "jobReference": {"projectId": PROJECT, "location": "US"},
            "configuration": {
                "query": {
                    "query": sql,
                    "useLegacySql": False,
                    "destinationTable": {
                        "projectId": PROJECT,
                        "datasetId": SCRATCH_DS,
                        "tableId": dest_table,
                    },
                    "writeDisposition": "WRITE_TRUNCATE",
                }
            },
        },
    )
    done = _wait_bq_job(token, job["jobReference"]["jobId"], "US")
    stats = (done.get("statistics") or {}).get("query") or {}
    gb_billed = int(stats.get("totalBytesBilled") or 0) / (1024 ** 3)
    est_usd = (gb_billed / 1024.0) * 6.25
    print(f"  ✓ Built {dest_table} in {time.time() - t0:.1f}s (billed {gb_billed:.2f} GB, ~${est_usd:.2f})", flush=True)
    return gb_billed


def _export_table_to_local(token: str, src_table: str, local_prefix: str) -> List[str]:
    gcs_uri = f"gs://{BUCKET}/bq_final/{local_prefix}_*.csv.gz"
    print(f"▶ [BQ Export] {PROJECT}.{SCRATCH_DS}.{src_table} -> {gcs_uri}", flush=True)
    job = _bq_req(
        token,
        "POST",
        f"projects/{PROJECT}/jobs",
        {
            "jobReference": {"projectId": PROJECT, "location": "US"},
            "configuration": {
                "extract": {
                    "sourceTable": {
                        "projectId": PROJECT,
                        "datasetId": SCRATCH_DS,
                        "tableId": src_table,
                    },
                    "destinationUris": [gcs_uri],
                    "destinationFormat": "CSV",
                    "compression": "GZIP",
                    "printHeader": True,
                }
            },
        },
    )
    _wait_bq_job(token, job["jobReference"]["jobId"], "US")
    os.makedirs(OUT_DIR, exist_ok=True)
    dl_cmd = [
        "docker", "run", "--rm",
        "-e", "CLOUDSDK_METRICS_REQUEST_ATTRIBUTION=agent-skills/1.0 (skill:gcloud)",
        "-v", f"{os.path.expanduser('~/.config/gcloud')}:/root/.config/gcloud",
        "-v", f"{OUT_DIR}:/out",
        GCLOUD_IMAGE,
        "gcloud", "storage", "cp",
        gcs_uri,
        "/out/",
        f"--project={PROJECT}", f"--configuration={CONFIG}", "--quiet",
    ]
    subprocess.check_call(dl_cmd)
    saved = sorted(f for f in os.listdir(OUT_DIR) if f.startswith(f"{local_prefix}_") and f.endswith(".csv.gz"))
    total_mb = sum(os.path.getsize(os.path.join(OUT_DIR, f)) for f in saved) / (1024 * 1024)
    print(f"  ✓ Downloaded {len(saved)} shard(s) ({total_mb:.1f} MB) -> {OUT_DIR}/{local_prefix}_*.csv.gz", flush=True)
    return saved


def load_into_postgres(steps: List[str]) -> None:
    conn = psycopg2.connect(_resolve_db_url())
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS oc_cross_state_officer_bridges (
                officer_name_norm TEXT NOT NULL,
                state_count       INTEGER NOT NULL,
                company_count     INTEGER NOT NULL,
                jurisdiction_code TEXT NOT NULL,
                company_number    TEXT NOT NULL,
                company_name      TEXT,
                position          TEXT,
                PRIMARY KEY (officer_name_norm, jurisdiction_code, company_number)
            );
            CREATE INDEX IF NOT EXISTS idx_oc_csob_co ON oc_cross_state_officer_bridges (jurisdiction_code, company_number);

            CREATE TABLE IF NOT EXISTS oc_phoenix_llc_lineage (
                jurisdiction_code      TEXT NOT NULL,
                hq_addr_norm           TEXT NOT NULL,
                shared_officer_norm    TEXT NOT NULL,
                dissolved_company_num  TEXT NOT NULL,
                dissolved_company_name TEXT,
                dissolution_date       TEXT,
                active_company_num     TEXT NOT NULL,
                active_company_name    TEXT,
                active_inc_date        TEXT,
                PRIMARY KEY (jurisdiction_code, dissolved_company_num, active_company_num)
            );
            CREATE INDEX IF NOT EXISTS idx_oc_phoenix_active ON oc_phoenix_llc_lineage (jurisdiction_code, active_company_num);

            CREATE TABLE IF NOT EXISTS oc_company_previous_names (
                jurisdiction_code TEXT NOT NULL,
                company_number    TEXT NOT NULL,
                current_name      TEXT,
                previous_names    TEXT NOT NULL,
                PRIMARY KEY (jurisdiction_code, company_number)
            );

            CREATE TABLE IF NOT EXISTS us_zcta_acs_housing_extended (
                zcta5                          TEXT PRIMARY KEY,
                total_pop                      INTEGER,
                total_housing_units            INTEGER,
                vacant_housing_units           INTEGER,
                vacancy_rate_pct               NUMERIC(5,2),
                pre_1980_lead_era_share_pct    NUMERIC(5,2),
                median_year_structure_built    INTEGER,
                poverty_rate_pct               NUMERIC(5,2),
                median_gross_rent              INTEGER,
                updated_at                     TIMESTAMPTZ DEFAULT NOW()
            );
            """
        )
    conn.commit()

    def _copy_prefix(prefix: str, table: str, cols: str, truncate: bool = True) -> int:
        files = sorted(f for f in os.listdir(OUT_DIR) if f.startswith(f"{prefix}_") and f.endswith(".csv.gz"))
        if not files:
            print(f"  ⚠ No shards found for {prefix}; skipping {table}", flush=True)
            return 0
        t0 = time.time()
        with conn.cursor() as cur:
            cur.execute(f"CREATE TEMP TABLE _stg_{table} (LIKE {table} INCLUDING DEFAULTS);")
            for fn in files:
                path = os.path.join(OUT_DIR, fn)
                with gzip.open(path, "rt", encoding="utf-8", errors="replace") as f:
                    cur.copy_expert(f"COPY _stg_{table} ({cols}) FROM STDIN WITH (FORMAT csv, HEADER true)", f)
            if truncate:
                cur.execute(f"TRUNCATE TABLE {table};")
            cur.execute(f"INSERT INTO {table} ({cols}) SELECT {cols} FROM _stg_{table} ON CONFLICT DO NOTHING;")
            cur.execute(f"SELECT COUNT(*) FROM {table};")
            cnt = int(cur.fetchone()[0])
            cur.execute(f"DROP TABLE _stg_{table};")
        conn.commit()
        print(f"  ✓ Loaded {cnt:,} rows into {table} in {time.time() - t0:.1f}s", flush=True)
        return cnt

    if "cross_state_officers" in steps:
        _copy_prefix("bq_cross_state_officer_bridges", "oc_cross_state_officer_bridges",
                     "officer_name_norm, state_count, company_count, jurisdiction_code, company_number, company_name, position")
    if "phoenix_llcs" in steps:
        _copy_prefix("bq_phoenix_llc_lineage", "oc_phoenix_llc_lineage",
                     "jurisdiction_code, hq_addr_norm, shared_officer_norm, dissolved_company_num, dissolved_company_name, dissolution_date, active_company_num, active_company_name, active_inc_date")
    if "previous_names" in steps:
        _copy_prefix("bq_company_previous_names", "oc_company_previous_names",
                     "jurisdiction_code, company_number, current_name, previous_names")
    if "acs_extended" in steps:
        _copy_prefix("bq_us_zcta_acs_extended", "us_zcta_acs_housing_extended",
                     "zcta5, total_pop, total_housing_units, vacant_housing_units, vacancy_rate_pct, pre_1980_lead_era_share_pct, median_year_structure_built, poverty_rate_pct, median_gross_rent")
    conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Final BigQuery 61-jur & Census ACS extracts billed to renter-help.")
    parser.add_argument(
        "--steps",
        nargs="+",
        default=["cross_state_officers", "phoenix_llcs", "previous_names", "acs_extended"],
        choices=["cross_state_officers", "phoenix_llcs", "previous_names", "acs_extended"],
    )
    parser.add_argument("--load-db", action="store_true", help="Also load exported .csv.gz shards into local Postgres")
    parser.add_argument("--load-only", action="store_true", help="Skip BigQuery and only load already-downloaded shards")
    args = parser.parse_args()

    os.makedirs(OUT_DIR, exist_ok=True)
    if args.load_only:
        load_into_postgres(args.steps)
        return 0

    token = _get_token()
    _ensure_scratch_dataset(token)
    states_sql = ",".join(f"'{s}'" for s in ACTIVE_STATES)
    total_gb = 0.0

    # 1. Cross-State Non-RA Human Officer Bridges across active + bonus states
    if "cross_state_officers" in args.steps:
        sql_off = f"""
        WITH clean_co AS (
          SELECT jurisdiction_code, company_number, TRIM(name) AS company_name
          FROM `{SRC_DS}.companies`
          WHERE jurisdiction_code IN ({states_sql})
            AND LOWER(TRIM(COALESCE(inactive, ''))) NOT IN ('true', 't', '1', 'yes')
            AND NOT REGEXP_CONTAINS(LOWER(COALESCE(company_type, '')), r'(non[- ]?profit|not[- ]?for[- ]?profit|non[- ]?stock|charit|relig|church|co-?op|condo)')
        ),
        clean_off AS (
          SELECT
            o.jurisdiction_code,
            o.company_number,
            c.company_name,
            REGEXP_REPLACE(UPPER(REGEXP_REPLACE(TRIM(o.name), r'[^A-Z ]+', ' ')), r'\\s+', ' ') AS officer_name_norm,
            TRIM(COALESCE(o.position, '')) AS position
          FROM `{SRC_DS}.officers` o
          JOIN clean_co c
            ON c.jurisdiction_code = o.jurisdiction_code AND c.company_number = o.company_number
          WHERE o.jurisdiction_code IN ({states_sql})
            AND COALESCE(o.end_date, '') = ''
            AND TRIM(COALESCE(o.name, '')) != ''
            AND NOT REGEXP_CONTAINS(LOWER(COALESCE(o.position, '')), r'\\b(agent|incorporator|organizer|process|registered)\\b')
            AND NOT REGEXP_CONTAINS(UPPER(o.name), r'\\b(LLC|INC|CORP|CORPORATION|COMPANY|LP|LLP|TRUST|BANK|SERVICES|SERVICE|AGENT|CSC|CT CORP|LEGALZOOM|COGENCY|INCORP|PARACORP|HOLDINGS|MANAGEMENT|PROPERTIES|GROUP|CAPITAL|PARTNERS|REALTY|ASSOCIATES)\\b')
        ),
        filtered_off AS (
          SELECT * FROM clean_off
          WHERE ARRAY_LENGTH(SPLIT(officer_name_norm, ' ')) BETWEEN 2 AND 4
            AND LENGTH(officer_name_norm) >= 7
        ),
        multi_state AS (
          SELECT
            officer_name_norm,
            COUNT(DISTINCT jurisdiction_code) AS state_count,
            COUNT(DISTINCT CONCAT(jurisdiction_code, '/', company_number)) AS company_count
          FROM filtered_off
          GROUP BY 1
          HAVING state_count >= 2 AND company_count BETWEEN 2 AND 25
        )
        SELECT
          m.officer_name_norm,
          m.state_count,
          m.company_count,
          f.jurisdiction_code,
          f.company_number,
          ANY_VALUE(f.company_name) AS company_name,
          ANY_VALUE(f.position) AS position
        FROM multi_state m
        JOIN filtered_off f ON f.officer_name_norm = m.officer_name_norm
        GROUP BY 1, 2, 3, 4, 5
        """
        total_gb += _run_query_to_table(token, "cross_state_officer_bridges", sql_off)
        _export_table_to_local(token, "cross_state_officer_bridges", "bq_cross_state_officer_bridges")

    # 2. Phoenix-LLC Lineage (dissolved LLC -> active LLC at same clean non-RA HQ + same human officer)
    if "phoenix_llcs" in args.steps:
        sql_phoenix = f"""
        WITH ra_hubs AS (
          SELECT DISTINCT addr_norm FROM `{SRC_DS}.derived_national_ra_hubs`
        ),
        co_addr AS (
          SELECT
            c.jurisdiction_code,
            c.company_number,
            TRIM(c.name) AS company_name,
            LOWER(TRIM(COALESCE(c.inactive, ''))) IN ('true', 't', '1', 'yes') AS is_inactive,
            COALESCE(c.incorporation_date, '') AS inc_date,
            COALESCE(c.dissolution_date, '') AS diss_date,
            REGEXP_REPLACE(
              UPPER(REGEXP_REPLACE(TRIM(COALESCE(NULLIF(n.in_full, ''), NULLIF(c.reg_in_full, ''))), r'[,.#]+', ' ')),
              r'\\s+', ' '
            ) AS hq_addr_norm
          FROM `{SRC_DS}.companies` c
          LEFT JOIN `{SRC_DS}.non_reg_addresses` n
            ON n.jurisdiction_code = c.jurisdiction_code AND n.company_number = c.company_number
          WHERE c.jurisdiction_code IN ({states_sql})
            AND REGEXP_CONTAINS(UPPER(COALESCE(c.name, '')), r'\\b(LLC|L L C|LP|L P|REALTY|PROPERTIES|HOLDINGS|APARTMENTS|HOUSING|RESIDENTIAL|MANAGEMENT|ESTATES)\\b')
            AND NOT REGEXP_CONTAINS(LOWER(COALESCE(c.company_type, '')), r'(non[- ]?profit|not[- ]?for[- ]?profit|non[- ]?stock|charit|relig)')
        ),
        clean_co_addr AS (
          SELECT * FROM co_addr
          WHERE LENGTH(hq_addr_norm) >= 14
            AND REGEXP_CONTAINS(hq_addr_norm, r'^\\d+\\s+')
            AND hq_addr_norm NOT IN (SELECT addr_norm FROM ra_hubs)
        ),
        hq_counts AS (
          SELECT hq_addr_norm
          FROM clean_co_addr
          GROUP BY 1
          HAVING COUNT(DISTINCT CONCAT(jurisdiction_code, '/', company_number)) BETWEEN 2 AND 40
        ),
        co_off AS (
          SELECT
            c.jurisdiction_code,
            c.company_number,
            c.company_name,
            c.is_inactive,
            c.inc_date,
            c.diss_date,
            c.hq_addr_norm,
            REGEXP_REPLACE(UPPER(REGEXP_REPLACE(TRIM(o.name), r'[^A-Z ]+', ' ')), r'\\s+', ' ') AS officer_norm
          FROM clean_co_addr c
          JOIN hq_counts h ON h.hq_addr_norm = c.hq_addr_norm
          JOIN `{SRC_DS}.officers` o
            ON o.jurisdiction_code = c.jurisdiction_code AND o.company_number = c.company_number
          WHERE TRIM(COALESCE(o.name, '')) != ''
            AND NOT REGEXP_CONTAINS(LOWER(COALESCE(o.position, '')), r'\\b(agent|incorporator|organizer|process|registered)\\b')
            AND NOT REGEXP_CONTAINS(UPPER(o.name), r'\\b(LLC|INC|CORP|CORPORATION|COMPANY|SERVICES|AGENT|CSC|LEGALZOOM|COGENCY)\\b')
        ),
        dissolved AS (
          SELECT * FROM co_off WHERE is_inactive = TRUE AND diss_date != ''
        ),
        active AS (
          SELECT * FROM co_off WHERE is_inactive = FALSE AND inc_date != ''
        )
        SELECT
          d.jurisdiction_code,
          d.hq_addr_norm,
          d.officer_norm AS shared_officer_norm,
          d.company_number AS dissolved_company_num,
          ANY_VALUE(d.company_name) AS dissolved_company_name,
          ANY_VALUE(d.diss_date) AS dissolution_date,
          a.company_number AS active_company_num,
          ANY_VALUE(a.company_name) AS active_company_name,
          ANY_VALUE(a.inc_date) AS active_inc_date
        FROM dissolved d
        JOIN active a
          ON a.jurisdiction_code = d.jurisdiction_code
         AND a.hq_addr_norm = d.hq_addr_norm
         AND a.officer_norm = d.officer_norm
         AND a.company_number != d.company_number
         AND a.inc_date >= d.inc_date
        GROUP BY 1, 2, 3, 4, 7
        """
        total_gb += _run_query_to_table(token, "phoenix_llc_lineage", sql_phoenix)
        _export_table_to_local(token, "phoenix_llc_lineage", "bq_phoenix_llc_lineage")

    # 3. Corporate Previous Names (rename lineage across active + bonus states)
    if "previous_names" in args.steps:
        sql_prev = f"""
        SELECT
          jurisdiction_code,
          company_number,
          TRIM(name) AS current_name,
          TRIM(previous_names) AS previous_names
        FROM `{SRC_DS}.companies`
        WHERE jurisdiction_code IN ({states_sql})
          AND TRIM(COALESCE(previous_names, '')) != ''
          AND TRIM(COALESCE(previous_names, '')) != '[]'
        """
        total_gb += _run_query_to_table(token, "company_previous_names", sql_prev)
        _export_table_to_local(token, "company_previous_names", "bq_company_previous_names")

    # 4. Extended US Census ACS 5-yr ZCTA (Pre-1940 historic/lead-era share, vacancy, poverty, median year built, gross rent)
    if "acs_extended" in args.steps:
        sql_acs = """
        SELECT
          geo_id AS zcta5,
          CAST(total_pop AS INT64) AS total_pop,
          CAST(housing_units AS INT64) AS total_housing_units,
          CAST(vacant_housing_units AS INT64) AS vacant_housing_units,
          ROUND(SAFE_DIVIDE(vacant_housing_units, NULLIF(housing_units, 0)) * 100, 2) AS vacancy_rate_pct,
          ROUND(SAFE_DIVIDE(COALESCE(housing_built_1939_or_earlier, 0), NULLIF(housing_units, 0)) * 100, 2) AS pre_1980_lead_era_share_pct,
          CAST(median_year_structure_built AS INT64) AS median_year_structure_built,
          ROUND(SAFE_DIVIDE(poverty, NULLIF(pop_determined_poverty_status, 0)) * 100, 2) AS poverty_rate_pct,
          CAST(renter_occupied_housing_units_paying_cash_median_gross_rent AS INT64) AS median_gross_rent
        FROM `bigquery-public-data.census_bureau_acs.zcta_2020_5yr`
        WHERE housing_units > 0
        """
        total_gb += _run_query_to_table(token, "us_zcta_acs_extended", sql_acs)
        _export_table_to_local(token, "us_zcta_acs_extended", "bq_us_zcta_acs_extended")

    est_total = (total_gb / 1024.0) * 6.25
    print(f"✅ Job #1 BigQuery extracts complete: {total_gb:.2f} GB billed (~${est_total:.2f} on renter-help)", flush=True)
    if args.load_db:
        load_into_postgres(args.steps)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
