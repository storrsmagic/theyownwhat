# Jurisdiction Optimization Report — `cohort-02-baltimore-boston`

- **Generated At**: `2026-12-08T10:31:51Z`
- **Overall Status**: **PASS** (`27/27` checks passed)
- **Jurisdictions Verified**: `BALTIMORE, BOSTON`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-12-08 02:14:18.859032+00, businesses=2026-12-08 02:09:13.11939+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 829 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 27 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI/FL=True; DatasetLanding includes MN=True; landing_cache CODE_CASE_DATASET_KEYS includes MN=True |
| `BALTIMORE` | `data_integrity` | `baltimore_db_volume` | **PASS** | properties=237,088 (>=200,000), networks=154,538 (>=140,000), registrations=41,854 |
| `BALTIMORE` | `ui_reality` | `baltimore_stats_matches_postgres` | **PASS** | API stats (237,088 lots / 154,538 nets) vs DB (237,088 lots / 154,538 nets) |
| `BALTIMORE` | `functional` | `baltimore_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `BALTIMORE` | `untangling` | `baltimore_third_party_exclusion_hygiene` | **PASS** | baltimore_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `BALTIMORE` | `functional` | `baltimore_code_cases_ranking` | **PASS** | Top violation network counts=[506, 296, 261, 211, 187], institutional_leaks=0 |
| `BALTIMORE` | `ui_reality` | `baltimore_network_detail_and_coordinate_reality` | **PASS** | network=network_baltimore_4916c054: props=751 (unique=751, expected=751), coords_checked=704 (out_of_bounds=0), principal_status=source_listed_person |
| `BALTIMORE` | `functional` | `baltimore_search_owner_and_network` | **PASS** | /api/baltimore/search?q='SHELBY COMPANY LLC' -> 10 results |
| `BALTIMORE` | `functional` | `baltimore_property_detail` | **PASS** | /api/baltimore/property/3970F175O -> HTTP 200 |
| `BALTIMORE` | `ui_reality` | `baltimore_official_records_embed` | **PASS** | /api/baltimore/official-records/3970F175O -> HTTP 200 (4614 bytes, live_records=True) |
| `BALTIMORE` | `untangling` | `baltimore_dhcd_registrations_and_enforcement` | **PASS** | baltimore_registrations=41,854, bbl_stats_rows=28,922 |
| `BALTIMORE` | `upstream_currency` | `upstream_probe:Baltimore baltegis dmxOwnership` | **PASS** | HTTP 200, live upstream count=237,088 |
| `BALTIMORE` | `upstream_currency` | `upstream_probe:Baltimore DHCD Rental Registrations & Licenses` | **PASS** | HTTP 200, live upstream count=106,064 |
| `BOSTON` | `data_integrity` | `boston_db_volume` | **PASS** | properties=184,552 (>=160,000), networks=122,592 (>=110,000), registrations=0 |
| `BOSTON` | `ui_reality` | `boston_stats_matches_postgres` | **PASS** | API stats (184,552 lots / 122,592 nets) vs DB (184,552 lots / 122,592 nets) |
| `BOSTON` | `functional` | `boston_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `BOSTON` | `untangling` | `boston_third_party_exclusion_hygiene` | **PASS** | boston_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `BOSTON` | `functional` | `boston_code_cases_ranking` | **PASS** | Top violation network counts=[7074, 5739, 5427, 5311, 4142], institutional_leaks=0 |
| `BOSTON` | `ui_reality` | `boston_network_detail_and_coordinate_reality` | **PASS** | network=network_boston_1405196980: props=602 (unique=602, expected=602), coords_checked=549 (out_of_bounds=0), principal_status=source_listed_person |
| `BOSTON` | `functional` | `boston_search_owner_and_network` | **PASS** | /api/boston/search?q='COTTAGE BROOK APAR' -> 10 results |
| `BOSTON` | `functional` | `boston_property_detail` | **PASS** | /api/boston/property/0903737400 -> HTTP 200 |
| `BOSTON` | `upstream_currency` | `upstream_probe:Analyze Boston Building Violations CKAN` | **PASS** | HTTP 200 |
