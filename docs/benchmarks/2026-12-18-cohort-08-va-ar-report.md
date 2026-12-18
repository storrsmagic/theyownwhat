# Jurisdiction Optimization Report — `cohort-08-va-ar`

- **Generated At**: `2026-12-18T15:06:03Z`
- **Overall Status**: **PASS** (`24/24` checks passed)
- **Jurisdictions Verified**: `VA, AR`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-12-18 02:00:40.340359+00, businesses=2026-12-18 02:00:40.203224+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 829 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 28 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI/FL=True; DatasetLanding includes MN=True; landing_cache CODE_CASE_DATASET_KEYS includes MN=True |
| `VA` | `data_integrity` | `va_db_volume` | **PASS** | properties=1,894,979 (>=1,800,000), networks=1,392,547 (>=900,000), registrations=0 |
| `VA` | `ui_reality` | `va_stats_matches_postgres` | **PASS** | API stats (1,894,979 lots / 1,392,547 nets) vs DB (1,894,979 lots / 1,392,547 nets) |
| `VA` | `functional` | `va_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `VA` | `untangling` | `va_third_party_exclusion_hygiene` | **PASS** | va_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `VA` | `functional` | `va_code_cases_ranking` | **PASS** | Top violation network counts=[94, 67, 67, 65, 64], institutional_leaks=0 |
| `VA` | `ui_reality` | `va_network_detail_and_coordinate_reality` | **PASS** | network=network_va_va-roanoke_county-0671-92-6091-72: props=605 (unique=605, expected=605), coords_checked=605 (out_of_bounds=0), principal_status=source_listed_person |
| `VA` | `functional` | `va_search_owner_and_network` | **PASS** | /api/va/search?q='FRALIN SP LLC' -> 10 results |
| `VA` | `functional` | `va_property_detail` | **PASS** | /api/va/property/VA-ROANOKE_COUNTY-0672-83-6338-68 -> HTTP 200 |
| `VA` | `upstream_currency` | `upstream_probe:Virginia VGIN Statewide Parcels MapServer` | **PASS** | HTTP 200, live upstream count=4,178,658 |
| `VA` | `upstream_currency` | `upstream_probe:Hampton Roads HRGeo Regional Parcels MapServer` | **PASS** | HTTP 200, live upstream count=481,379 |
| `AR` | `data_integrity` | `ar_db_volume` | **PASS** | properties=2,139,431 (>=1,800,000), networks=1,232,171 (>=1,000,000), registrations=0 |
| `AR` | `ui_reality` | `ar_stats_matches_postgres` | **PASS** | API stats (2,139,431 lots / 1,232,171 nets) vs DB (2,139,431 lots / 1,232,171 nets) |
| `AR` | `functional` | `ar_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `AR` | `untangling` | `ar_third_party_exclusion_hygiene` | **PASS** | ar_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `AR` | `ui_reality` | `ar_network_detail_and_coordinate_reality` | **PASS** | network=network_ar_049-420-22012-000: props=1396 (unique=1396, expected=1396), coords_checked=1396 (out_of_bounds=0), principal_status=unresolved_entity |
| `AR` | `functional` | `ar_search_owner_and_network` | **PASS** | /api/ar/search?q='LAND OF LAND INC' -> 10 results |
| `AR` | `functional` | `ar_property_detail` | **PASS** | /api/ar/property/135-258-00023-000 -> HTTP 200 |
| `AR` | `upstream_currency` | `upstream_probe:Arkansas GIS Office Statewide Parcels FeatureServer` | **PASS** | HTTP 200, live upstream count=2,149,446 |
