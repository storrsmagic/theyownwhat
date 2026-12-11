# Jurisdiction Optimization Report — `cohort-04-minneapolis-ct-muni-a`

- **Generated At**: `2026-12-11T13:30:56Z`
- **Overall Status**: **PASS** (`22/22` checks passed)
- **Jurisdictions Verified**: `MINNEAPOLIS, CT_MUNI_COHORT_A`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-12-11 02:34:47.451448+00, businesses=2026-12-11 02:22:35.915921+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 829 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 28 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI/FL=True; DatasetLanding includes MN=True; landing_cache CODE_CASE_DATASET_KEYS includes MN=True |
| `MINNEAPOLIS` | `data_integrity` | `minneapolis_db_volume` | **PASS** | properties=22,144 (>=18,000), networks=13,396 (>=10,000), registrations=22,144 |
| `MINNEAPOLIS` | `ui_reality` | `minneapolis_stats_matches_postgres` | **PASS** | API stats (22,144 lots / 13,396 nets) vs DB (22,144 lots / 13,396 nets) |
| `MINNEAPOLIS` | `functional` | `minneapolis_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `MINNEAPOLIS` | `untangling` | `minneapolis_third_party_exclusion_hygiene` | **PASS** | minneapolis_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `MINNEAPOLIS` | `functional` | `minneapolis_code_cases_ranking` | **PASS** | Top violation network counts=[1895, 1706, 1697, 1636, 1548], institutional_leaks=0 |
| `MINNEAPOLIS` | `ui_reality` | `minneapolis_network_detail_and_coordinate_reality` | **PASS** | network=network_minneapolis_2402924110225: props=225 (unique=225, expected=225), coords_checked=225 (out_of_bounds=0), principal_status=source_listed_person |
| `MINNEAPOLIS` | `functional` | `minneapolis_search_owner_and_network` | **PASS** | /api/minneapolis/search?q='CHAD D KRAFT' -> 10 results |
| `MINNEAPOLIS` | `functional` | `minneapolis_property_detail` | **PASS** | /api/minneapolis/property/2402924420035 -> HTTP 200 |
| `MINNEAPOLIS` | `untangling` | `minneapolis_full_licenses_and_violations` | **PASS** | minneapolis_properties=22,144, total_violations=183,828 |
| `MINNEAPOLIS` | `upstream_currency` | `upstream_probe:Minneapolis Active Rental Licenses` | **PASS** | HTTP 200, live upstream count=23,320 |
| `MINNEAPOLIS` | `upstream_currency` | `upstream_probe:Minneapolis Regulatory Services CaseViolations` | **PASS** | HTTP 200, live upstream count=384,191 |
| `CT_MUNI_COHORT_A` | `freshness` | `ct_muni_cohort_a_no_stuck_running_locks` | **PASS** | Audited 8 CT towns (HARTFORD, NEW HAVEN, BRIDGEPORT, STAMFORD, EAST HARTFORD, GREENWICH, GROTON, NORWALK); stuck_running=[] |
| `CT_MUNI_COHORT_A` | `functional` | `ct_muni_insights:HARTFORD` | **PASS** | GET /api/insights?city=HARTFORD -> HTTP 200 |
| `CT_MUNI_COHORT_A` | `functional` | `ct_muni_insights:NEW HAVEN` | **PASS** | GET /api/insights?city=NEW HAVEN -> HTTP 200 |
| `CT_MUNI_COHORT_A` | `functional` | `ct_muni_insights:BRIDGEPORT` | **PASS** | GET /api/insights?city=BRIDGEPORT -> HTTP 200 |
| `CT_MUNI_COHORT_A` | `functional` | `ct_muni_insights:STAMFORD` | **PASS** | GET /api/insights?city=STAMFORD -> HTTP 200 |
