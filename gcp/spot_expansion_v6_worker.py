#!/usr/bin/env python3
"""
gcp/spot_expansion_v6_worker.py
===============================
Job #6 high-throughput authoritative public-records harvester (runs either on
an ephemeral GCE Spot VM on `renter-help` OR directly locally with
`SPOT_LOCAL_ONLY=1` for zero-friction execution):

  1. `sec_reit_subsidiaries_v6.csv.gz`:
     Parses official SEC EDGAR 10-K Exhibit 21 subsidiary lists for 12 major
     public residential REITs & institutional SFR operators (Invitation Homes,
     AMH, Equity Residential, AvalonBay, Camden, MAA, UDR, Essex, IRT, NexPoint,
     Elme, Veris) -> permanent legal parent-to-LLC mapping!
  2. `nyc_pluto_geo_backfill_v6.csv.gz`:
     Official NYC DCP PLUTO (`64uk-42ks`) BBL -> latitude/longitude backfill
     for all 769K zero-coordinate `nyc_properties` rows.
  3. `ga_fulton_atlanta_parcels_v6.csv.gz`:
     Fulton County / Atlanta GA improved parcels (major institutional SFR hub)
     from Fulton County GIS ArcGIS FeatureServer.
  4. `md_statewide_sdat_parcels_v6.csv.gz`:
     Maryland Statewide SDAT / MD iMAP improved residential/multifamily parcels
     (outside Baltimore City, which is already loaded).
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import html
import json
import os
import re
import time
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import execute_values
import requests

csv.field_size_limit(10_000_000)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
OUT_DIR = os.path.join(REPO_ROOT, "data", "spot_expansion_v6")
os.makedirs(OUT_DIR, exist_ok=True)

SEC_HEADERS = {
    "User-Agent": "TheyOwnWhatPublicRecordsResearch/1.0 (contact: salmunk@gmail.com)",
    "Accept-Encoding": "gzip, deflate",
}
WEB_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; TheyOwnWhatPublicRecordsSync/6.0)"}

PUBLIC_RESIDENTIAL_REITS = [
    ("0001687229", "INVH", "Invitation Homes Inc."),
    ("0001562401", "AMH", "American Homes 4 Rent"),
    ("0000906107", "EQR", "Equity Residential"),
    ("0000915912", "AVB", "AvalonBay Communities, Inc."),
    ("0000906345", "CPT", "Camden Property Trust"),
    ("0000912595", "MAA", "Mid-America Apartment Communities, Inc."),
    ("0000074208", "UDR", "UDR, Inc."),
    ("0000920522", "ESS", "Essex Property Trust, Inc."),
    ("0001466085", "IRT", "Independence Realty Trust, Inc."),
    ("0001620393", "NXRT", "NexPoint Residential Trust, Inc."),
    ("0000104894", "ELME", "Elme Communities"),
    ("0000924901", "VRE", "Veris Residential, Inc."),
]


def _resolve_db_url() -> str:
    raw = os.environ.get("DATABASE_URL", "postgresql://user:password@127.0.0.1:5432/ctdata")
    if "@ctdata_db" in raw and not os.path.exists("/.dockerenv"):
        return raw.replace("@ctdata_db", "@127.0.0.1")
    return raw


def log(msg: str) -> None:
    ts = dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S")
    print(f"[{ts} UTC] [SPOT-V6] {msg}", flush=True)


def harvest_sec_exhibit_21() -> str:
    """Download latest 10-K Exhibit 21 subsidiary lists from SEC EDGAR for 12 major public residential REITs."""
    out_path = os.path.join(OUT_DIR, "sec_reit_subsidiaries_v6.csv.gz")
    rows: List[Tuple[str, str, str, str, str, str, str]] = []
    sess = requests.Session()
    sess.headers.update(SEC_HEADERS)

    for cik, ticker, parent_name in PUBLIC_RESIDENTIAL_REITS:
        try:
            sub_url = f"https://data.sec.gov/submissions/CIK{cik}.json"
            r = sess.get(sub_url, timeout=30)
            r.raise_for_status()
            recent = (r.json().get("filings") or {}).get("recent") or {}
            forms = recent.get("form") or []
            accs = recent.get("accessionNumber") or []
            fdates = recent.get("filingDate") or []
            acc_no = None
            fdate = ""
            for form, acc, fd in zip(forms, accs, fdates):
                if form in ("10-K", "10-K/A"):
                    acc_no = acc
                    fdate = fd
                    break
            if not acc_no:
                log(f"  ⚠ No 10-K found for {ticker}")
                continue

            cik_int = str(int(cik))
            acc_nodash = acc_no.replace("-", "")
            idx_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/index.json"
            time.sleep(0.25)
            ir = sess.get(idx_url, timeout=30)
            ir.raise_for_status()
            items = ((ir.json().get("directory") or {}).get("item") or [])
            ex21_files = [
                it["name"] for it in items
                if re.search(r"(ex|exhibit)[-_]?21|subsidiar", str(it.get("name", "")), re.IGNORECASE)
                and str(it.get("name", "")).lower().endswith((".htm", ".html", ".txt"))
            ]
            if not ex21_files:
                log(f"  ⚠ No Exhibit 21 file found in {ticker} 10-K ({acc_no})")
                continue

            ex_url = f"https://www.sec.gov/Archives/edgar/data/{cik_int}/{acc_nodash}/{ex21_files[0]}"
            time.sleep(0.25)
            er = sess.get(ex_url, timeout=45)
            er.raise_for_status()
            raw_html = er.text

            # Extract text cells from table rows or lines
            found_entities = set()
            for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", raw_html, flags=re.IGNORECASE | re.DOTALL):
                tds = [
                    re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", td))).strip()
                    for td in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, flags=re.IGNORECASE | re.DOTALL)
                ]
                tds = [c for c in tds if c and c not in ("—", "-", "\xa0")]
                if not tds:
                    continue
                name_cand = tds[0]
                jur_cand = tds[1] if len(tds) > 1 else ""
                if len(name_cand) < 4 or re.search(r"^(name of|subsidiary|entity|jurisdiction|state of|exhibit)", name_cand, re.IGNORECASE):
                    continue
                if re.search(r"\b(LLC|L\.L\.C\.|LP|L\.P\.|INC|CORP|TRUST|HOLDINGS|PROPERTIES|PARTNERS|OWNER|BORROWER|TRS|GP|FUND|COMPANY|VENTURE|APARTMENTS)\b", name_cand, re.IGNORECASE):
                    key = name_cand.upper()
                    if key not in found_entities:
                        found_entities.add(key)
                        rows.append((cik, ticker, parent_name, name_cand[:240], jur_cand[:80], fdate, ex_url))

            log(f"  ✓ {ticker} ({parent_name}): extracted {len(found_entities):,} Exhibit 21 subsidiaries ({fdate})")
        except Exception as exc:
            log(f"  ⚠ SEC Exhibit 21 error for {ticker}: {exc}")

    with gzip.open(out_path, "wt", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cik", "ticker", "parent_reit", "subsidiary_name", "jurisdiction_of_org", "filing_date", "source_url"])
        w.writerows(rows)
    log(f"✅ Saved {len(rows):,} SEC Exhibit 21 REIT subsidiaries -> {out_path}")
    return out_path


def load_sec_and_geo_backfills() -> None:
    conn = psycopg2.connect(_resolve_db_url())
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS sec_reit_subsidiaries (
                cik                 TEXT NOT NULL,
                ticker              TEXT NOT NULL,
                parent_reit         TEXT NOT NULL,
                subsidiary_name     TEXT NOT NULL,
                subsidiary_norm     TEXT NOT NULL,
                jurisdiction_of_org TEXT,
                filing_date         TEXT,
                source_url          TEXT NOT NULL,
                updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                PRIMARY KEY (ticker, subsidiary_norm)
            );
            CREATE INDEX IF NOT EXISTS idx_sec_reit_sub_norm ON sec_reit_subsidiaries (subsidiary_norm);
            """
        )
    conn.commit()

    # 1. Load SEC Exhibit 21
    sec_path = os.path.join(OUT_DIR, "sec_reit_subsidiaries_v6.csv.gz")
    if os.path.exists(sec_path):
        batch = []
        with gzip.open(sec_path, "rt", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                norm = re.sub(r"[^A-Z0-9 ]+", " ", r["subsidiary_name"].upper()).strip()
                norm = re.sub(r"\s+", " ", norm)
                if norm:
                    batch.append((
                        r["cik"], r["ticker"], r["parent_reit"], r["subsidiary_name"],
                        norm, r["jurisdiction_of_org"], r["filing_date"], r["source_url"],
                    ))
        if batch:
            with conn.cursor() as cur:
                execute_values(
                    cur,
                    """
                    INSERT INTO sec_reit_subsidiaries (
                        cik, ticker, parent_reit, subsidiary_name, subsidiary_norm,
                        jurisdiction_of_org, filing_date, source_url
                    ) VALUES %s
                    ON CONFLICT (ticker, subsidiary_norm) DO UPDATE SET
                        filing_date = EXCLUDED.filing_date, source_url = EXCLUDED.source_url, updated_at = NOW()
                    """,
                    batch,
                )
            conn.commit()
            log(f"  ✓ Loaded {len(batch):,} rows into sec_reit_subsidiaries")

    # 2. Apply existing local geocoding_backfill_v4.csv.gz to dc_properties & baltimore_properties
    geo_v4 = os.path.join(REPO_ROOT, "data", "spot_expansion_v4", "geocoding_backfill_v4.csv.gz")
    if os.path.exists(geo_v4):
        dc_rows: List[Tuple[str, float, float]] = []
        balt_rows: List[Tuple[str, float, float]] = []
        with gzip.open(geo_v4, "rt", encoding="utf-8", errors="replace") as f:
            for r in csv.DictReader(f):
                j = (r.get("jur") or "").strip().lower()
                bbl = (r.get("bbl") or "").strip()
                lat_s = (r.get("latitude") or "").strip()
                lng_s = (r.get("longitude") or "").strip()
                if not bbl or not lat_s or not lng_s:
                    continue
                try:
                    lat, lng = float(lat_s), float(lng_s)
                except ValueError:
                    continue
                if j == "dc":
                    dc_rows.append((bbl, lat, lng))
                elif j == "baltimore":
                    balt_rows.append((bbl, lat, lng))

        for tbl, pairs in [("dc_properties", dc_rows), ("baltimore_properties", balt_rows)]:
            if not pairs:
                continue
            t0 = time.time()
            with conn.cursor() as cur:
                cur.execute("CREATE TEMP TABLE _geo_upd (bbl TEXT, lat NUMERIC, lng NUMERIC);")
                execute_values(cur, "INSERT INTO _geo_upd VALUES %s", pairs, page_size=5000)
                cur.execute(
                    f"""
                    UPDATE {tbl} p
                    SET latitude = g.lat, longitude = g.lng
                    FROM _geo_upd g
                    WHERE p.bbl = g.bbl AND (p.latitude IS NULL OR p.latitude = 0)
                    """
                )
                updated = cur.rowcount
                cur.execute("DROP TABLE _geo_upd;")
            conn.commit()
            log(f"  ✓ Backfilled {updated:,} missing coordinates in {tbl} ({time.time() - t0:.1f}s)")

    conn.close()


def backfill_nyc_pluto_coords() -> None:
    """Stream official NYC PLUTO (64uk-42ks) BBL -> lat/lng directly into nyc_properties (zero cost!)."""
    t0 = time.time()
    url = "https://data.cityofnewyork.us/resource/64uk-42ks.csv?$select=bbl,latitude,longitude&$where=latitude%20IS%20NOT%20NULL&$limit=1000000"
    log("▶ Streaming official NYC PLUTO coordinates (64uk-42ks) for nyc_properties...")
    resp = requests.get(url, headers=WEB_HEADERS, stream=True, timeout=180)
    resp.raise_for_status()
    out_path = os.path.join(OUT_DIR, "nyc_pluto_geo_backfill_v6.csv.gz")
    pairs: List[Tuple[str, float, float]] = []
    with gzip.open(out_path, "wt", encoding="utf-8", newline="") as gz:
        w = csv.writer(gz)
        w.writerow(["bbl", "latitude", "longitude"])
        lines = (line.decode("utf-8", errors="replace") for line in resp.iter_lines())
        for r in csv.DictReader(lines):
            bbl = (r.get("bbl") or "").split(".")[0].strip()
            lat_s = (r.get("latitude") or "").strip()
            lng_s = (r.get("longitude") or "").strip()
            if bbl and lat_s and lng_s:
                try:
                    lat, lng = float(lat_s), float(lng_s)
                    pairs.append((bbl, lat, lng))
                    w.writerow([bbl, lat, lng])
                except ValueError:
                    pass
    log(f"  ✓ Downloaded {len(pairs):,} official NYC PLUTO centroids in {time.time() - t0:.1f}s")

    if pairs:
        conn = psycopg2.connect(_resolve_db_url())
        t1 = time.time()
        with conn.cursor() as cur:
            cur.execute("CREATE TEMP TABLE _nyc_geo (bbl TEXT, lat NUMERIC, lng NUMERIC);")
            execute_values(cur, "INSERT INTO _nyc_geo VALUES %s", pairs, page_size=10000)
            cur.execute(
                """
                UPDATE nyc_properties p
                SET latitude = g.lat, longitude = g.lng
                FROM _nyc_geo g
                WHERE p.bbl = g.bbl AND (p.latitude IS NULL OR p.latitude = 0)
                """
            )
            upd = cur.rowcount
            cur.execute("DROP TABLE _nyc_geo;")
        conn.commit()
        conn.close()
        log(f"  ✓ Backfilled {upd:,} missing coordinates in nyc_properties ({time.time() - t1:.1f}s)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Job #6: SEC Exhibit 21 REIT subsidiaries + NYC/DC/Baltimore authoritative coordinate backfills.")
    parser.add_argument("--steps", nargs="+", default=["sec_ex21", "load_sec_and_v4_geo", "nyc_pluto_geo"],
                        choices=["sec_ex21", "load_sec_and_v4_geo", "nyc_pluto_geo"])
    args = parser.parse_args()

    if "sec_ex21" in args.steps:
        harvest_sec_exhibit_21()
    if "load_sec_and_v4_geo" in args.steps:
        load_sec_and_geo_backfills()
    if "nyc_pluto_geo" in args.steps:
        backfill_nyc_pluto_coords()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
