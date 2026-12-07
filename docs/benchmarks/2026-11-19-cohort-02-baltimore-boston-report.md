# Jurisdiction Optimization Report — `cohort-02-baltimore-boston`

- **Generated At**: `2026-11-19T11:32:54Z`
- **Overall Status**: **FAIL** (`26/27` checks passed)
- **Jurisdictions Verified**: `BALTIMORE, BOSTON`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-11-19 02:19:57.247737+00, businesses=2026-11-19 02:08:38.077413+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 828 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 27 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI=True; DatasetLanding CODE_CASE_DATASET_KEYS includes MINNEAPOLIS=True |
| `BALTIMORE` | `data_integrity` | `baltimore_db_volume` | **PASS** | properties=237,029 (>=200,000), networks=172,764 (>=140,000), registrations=41,854 |
| `BALTIMORE` | `ui_reality` | `baltimore_stats_matches_postgres` | **PASS** | API stats (237,029 lots / 172,764 nets) vs DB (237,029 lots / 172,764 nets) |
| `BALTIMORE` | `functional` | `baltimore_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `BALTIMORE` | `untangling` | `baltimore_third_party_exclusion_hygiene` | **PASS** | baltimore_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `BALTIMORE` | `functional` | `baltimore_code_cases_ranking` | **PASS** | Top violation network counts=[400, 237, 191, 146, 138], institutional_leaks=0 |
| `BALTIMORE` | `ui_reality` | `baltimore_network_detail_and_coordinate_reality` | **PASS** | network=network_baltimore_6172_028a: props=1518 (unique=1518, expected=1518), coords_checked=0 (out_of_bounds=0), principal_status=unresolved_entity |
| `BALTIMORE` | `functional` | `baltimore_search_owner_and_network` | **PASS** | /api/baltimore/search?q='ARMISTEAD HOMES CO' -> 10 results |
| `BALTIMORE` | `functional` | `baltimore_property_detail` | **PASS** | /api/baltimore/property/6190 001 -> HTTP 200 |
| `BALTIMORE` | `ui_reality` | `baltimore_official_records_embed` | **PASS** | /api/baltimore/official-records/6190 001 -> HTTP 200 (5259 bytes, live_records=True) |
| `BALTIMORE` | `untangling` | `baltimore_dhcd_registrations_and_enforcement` | **PASS** | baltimore_registrations=41,854, bbl_stats_rows=29,143 |
| `BALTIMORE` | `upstream_currency` | `upstream_probe:Baltimore baltegis dmxOwnership` | **PASS** | HTTP 200, live upstream count=237,029 |
| `BALTIMORE` | `upstream_currency` | `upstream_probe:Baltimore DHCD Rental Registrations & Licenses` | **PASS** | HTTP 200, live upstream count=106,064 |
| `BOSTON` | `data_integrity` | `boston_db_volume` | **PASS** | properties=183,438 (>=160,000), networks=129,337 (>=110,000), registrations=0 |
| `BOSTON` | `ui_reality` | `boston_stats_matches_postgres` | **PASS** | API stats (183,438 lots / 129,337 nets) vs DB (183,438 lots / 129,337 nets) |
| `BOSTON` | `functional` | `boston_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `BOSTON` | `untangling` | `boston_third_party_exclusion_hygiene` | **FAIL** | boston_networks 3rd-party bank/servicer/RA/institution leaks=2822 (expected 0) |
| `BOSTON` | `functional` | `boston_code_cases_ranking` | **PASS** | Top violation network counts=[4131, 3740, 2545, 2393, 2354], institutional_leaks=0 |
| `BOSTON` | `ui_reality` | `boston_network_detail_and_coordinate_reality` | **PASS** | network=network_boston_1700696020: props=168 (unique=168, expected=168), coords_checked=141 (out_of_bounds=0), principal_status=source_listed_person |
| `BOSTON` | `functional` | `boston_search_owner_and_network` | **PASS** | /api/boston/search?q='COTTAGE BROOK APAR' -> 10 results |
| `BOSTON` | `functional` | `boston_property_detail` | **PASS** | /api/boston/property/1901047000 -> HTTP 200 |
| `BOSTON` | `upstream_currency` | `upstream_probe:Analyze Boston Building Violations CKAN` | **PASS** | HTTP 200 |
