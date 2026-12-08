# They Own WHAT?? — Engineering & Agent Assurance Guidelines

*They Own WHAT??* is a public-interest real-estate ownership, code-enforcement, and corporate-registry graph across 20+ U.S. state and municipal jurisdictions. Because journalists, legal-aid attorneys, tenants, and researchers rely on these records, **epistemic honesty and provenance accuracy take precedence over recall or convenience**.

All human contributors and AI coding agents working in this repository must follow these invariants:

## 1. Strict Source-Only Provenance
- **Zero fabricated or hardcoded links:** Every property record, deed owner, tax-bill mailing address, corporate principal, code violation, rental license, subsidy, and eviction count must come directly from official government open-data portals, county/state GIS tax rolls, federal HUD/USDA datasets, or Secretary of State / OpenCorporates filings.
- **Never hardcode pairwise merges:** If a valid ownership connection is missed, improve the generalized, source-backed linking or normalization logic and add a regression test — never hardcode specific owner pairs or manual overrides into the clustering builder.
- **Expose unknowns & vintages honestly:** Surface `external_last_updated`, upstream publication dates, and snapshot vs. live-feed status via `/api/completeness` (`data_source_status`) rather than masking data lag.

## 2. Anti-False-Positive Graph Invariants
- **Third-party hub quarantine:** Registered-agent offices, law firms, CPA/tax-billing servicers, mortgage servicers, government/REO custodians, and unrelated third-party fee property managers must be quarantined from bridging unrelated deed owners into false "megaclusters."
- **Common-name homonym guards:** Two-token individual names (e.g., `JOHN SMITH`) on registrations or deeds must pass HQ-concentration and dispersion checks before bridging distinct entities.
- **Brokerages are not owners:** Never attribute an individual or family trust's properties to a real-estate sales brokerage where the owner holds an agent license.

## 3. Stale-Deed Feedback & Upstream Freshness Protocol
- **Never merge seller and buyer:** When reviewer feedback (`/review`) or user reports indicate a recent sale or deed transfer, do **not** merge prior and current owners, and do not stop at "queued for human review."
- **Verify and refresh upstream GIS layers:** Confirm the parcel's jurisdiction from `bbl` / `source_system`, check upstream edit dates and superseding sibling layers via `api/source_freshness.py::check_upstream_freshness()` (watch for frozen year-suffixed layers like `..._2025` superseded by live layers), and trigger a roll refresh when newer upstream data exists.

## 4. Human Sign-Off for External Operator Labels
- **Two-tier representative profiles (`updater/post_rebuild_label_audit.py`):**
  - *Tier 1 (Deterministic):* Derived strictly from loaded corporate-registry officers, entity prefixes, and shared HQ addresses (`network_representative_profiles`).
  - *Tier 2 (External Public-Source Proposals):* Web-grounded parent-brand proposals are queued as `pending_review` in `network_label_audit_candidates` with verbatim snippets and non-search primary URLs. **Never auto-publish Tier-2 external labels without human maintainer sign-off.**

## 5. Normalization, Resilience & Verification
- **Canonical normalization:** Use `normalize_person_name()`, `canonicalize_person_name()`, `normalize_business_name()`, and `canonicalize_business_name()` in `api/shared_utils.py`, and strip non-printable characters (such as `\xA0`) when ingesting municipal strings.
- **Outage resilience:** Never wipe existing `*_properties`, `*_networks`, or `*_bbl_stats` tables before an upstream fetch succeeds above its completeness floor; degrade gracefully (`partial_live`) during temporary upstream `503` / WAF outages.
- **Pre-change & post-change verification:** Inspect `ctdata_api`, `ctdata_updater`, and `ctdata_nginx` container logs, understand the affected pipeline end-to-end, and run the relevant `unittest` suites under `tests/` before concluding work.
