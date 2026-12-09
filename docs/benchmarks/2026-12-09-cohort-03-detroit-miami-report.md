# Jurisdiction Optimization Report — `cohort-03-detroit-miami`

- **Generated At**: `2026-12-09T11:13:07Z`
- **Overall Status**: **PASS** (`24/24` checks passed)
- **Jurisdictions Verified**: `DETROIT, MIAMI`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-12-09 02:07:07.963766+00, businesses=2026-12-09 02:04:04.102705+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 829 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 28 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI/FL=True; DatasetLanding includes MN=True; landing_cache CODE_CASE_DATASET_KEYS includes MN=True |
| `DETROIT` | `data_integrity` | `detroit_db_volume` | **PASS** | properties=377,907 (>=350,000), networks=185,048 (>=170,000), registrations=45,921 |
| `DETROIT` | `ui_reality` | `detroit_stats_matches_postgres` | **PASS** | API stats (377,907 lots / 185,048 nets) vs DB (377,907 lots / 185,048 nets) |
| `DETROIT` | `functional` | `detroit_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `DETROIT` | `untangling` | `detroit_third_party_exclusion_hygiene` | **PASS** | detroit_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `DETROIT` | `functional` | `detroit_code_cases_ranking` | **PASS** | Top violation network counts=[6150, 4056, 2116, 1794, 1741], institutional_leaks=0 |
| `DETROIT` | `ui_reality` | `detroit_network_detail_and_coordinate_reality` | **PASS** | network=network_detroit_19000199.002l: props=1535 (unique=1535, expected=1535), coords_checked=1535 (out_of_bounds=0), principal_status=source_listed_person |
| `DETROIT` | `functional` | `detroit_search_owner_and_network` | **PASS** | /api/detroit/search?q='HANTZ WOODLANDS LL' -> 10 results |
| `DETROIT` | `functional` | `detroit_property_detail` | **PASS** | /api/detroit/property/19000525. -> HTTP 200 |
| `DETROIT` | `upstream_currency` | `upstream_probe:Detroit BSEED Rental Registrations` | **PASS** | HTTP 200, live upstream count=46,335 |
| `MIAMI` | `data_integrity` | `miami_db_volume` | **PASS** | properties=538,053 (>=500,000), networks=420,733 (>=380,000), registrations=2,820 |
| `MIAMI` | `ui_reality` | `miami_stats_matches_postgres` | **PASS** | API stats (538,053 lots / 420,733 nets) vs DB (538,053 lots / 420,733 nets) |
| `MIAMI` | `functional` | `miami_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `MIAMI` | `untangling` | `miami_third_party_exclusion_hygiene` | **PASS** | miami_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `MIAMI` | `functional` | `miami_code_cases_ranking` | **PASS** | Top violation network counts=[78, 48, 21, 19, 19], institutional_leaks=0 |
| `MIAMI` | `ui_reality` | `miami_network_detail_and_coordinate_reality` | **PASS** | network=network_miami_3079020120640: props=1963 (unique=1963, expected=1963), coords_checked=1963 (out_of_bounds=0), principal_status=source_listed_person |
| `MIAMI` | `functional` | `miami_search_owner_and_network` | **PASS** | /api/miami/search?q='SRP SUB LLC' -> 10 results |
| `MIAMI` | `functional` | `miami_property_detail` | **PASS** | /api/miami/property/0622290280230 -> HTTP 200 |
| `MIAMI` | `upstream_currency` | `upstream_probe:Miami-Dade Property Point View` | **PASS** | HTTP 200, live upstream count=944,487 |
