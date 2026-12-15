# Jurisdiction Optimization Report — `cohort-06-fl-nys`

- **Generated At**: `2026-12-13T12:07:10Z`
- **Overall Status**: **PASS** (`25/25` checks passed)
- **Jurisdictions Verified**: `FL, NYS`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-12-13 02:22:10.72535+00, businesses=2026-12-13 02:18:04.624314+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 829 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 28 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI/FL=True; DatasetLanding includes MN=True; landing_cache CODE_CASE_DATASET_KEYS includes MN=True |
| `FL` | `data_integrity` | `fl_db_volume` | **PASS** | properties=3,404,099 (>=2,500,000), networks=1,995,035 (>=1,200,000), registrations=8,162 |
| `FL` | `ui_reality` | `fl_stats_matches_postgres` | **PASS** | API stats (3,404,099 lots / 1,995,035 nets) vs DB (3,404,099 lots / 1,995,035 nets) |
| `FL` | `functional` | `fl_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `FL` | `untangling` | `fl_third_party_exclusion_hygiene` | **PASS** | fl_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `FL` | `functional` | `fl_code_cases_ranking` | **PASS** | Top violation network counts=[686, 494, 483, 446, 390], institutional_leaks=0 |
| `FL` | `ui_reality` | `fl_network_detail_and_coordinate_reality` | **PASS** | network=network_fl_c63-000-993-7325-0: props=22493 (unique=22493, expected=22493), coords_checked=22493 (out_of_bounds=0), principal_status=source_listed_person |
| `FL` | `functional` | `fl_search_owner_and_network` | **PASS** | /api/fl/search?q='SRP SUB LLC' -> 10 results |
| `FL` | `functional` | `fl_property_detail` | **PASS** | /api/fl/property/C16-000-056-5056-9 -> HTTP 200 |
| `FL` | `upstream_currency` | `upstream_probe:FloridaGIO Statewide Parcels FeatureServer` | **PASS** | HTTP 200, live upstream count=10,949,394 |
| `NYS` | `data_integrity` | `ny_db_volume` | **PASS** | properties=2,286,296 (>=1,000,000), networks=2,581,857 (>=600,000), registrations=227,783 |
| `NYS` | `ui_reality` | `ny_stats_matches_postgres` | **PASS** | API stats (2,286,296 lots / 2,581,857 nets) vs DB (2,286,296 lots / 2,581,857 nets) |
| `NYS` | `functional` | `ny_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `NYS` | `untangling` | `ny_third_party_exclusion_hygiene` | **PASS** | ny_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `NYS` | `functional` | `ny_code_cases_ranking` | **PASS** | Top violation network counts=[124900, 95548, 68158, 57838, 48458], institutional_leaks=0 |
| `NYS` | `ui_reality` | `ny_network_detail_and_coordinate_reality` | **PASS** | network=network_ny_ny-14308909301000010122000000: props=642 (unique=642, expected=642), coords_checked=642 (out_of_bounds=0), principal_status=unresolved_entity |
| `NYS` | `functional` | `ny_search_owner_and_network` | **PASS** | /api/ny/search?q='Sky Harbor Propert' -> 10 results |
| `NYS` | `functional` | `ny_property_detail` | **PASS** | /api/ny/property/NY-14308909202000030240000001 -> HTTP 200 |
| `NYS` | `upstream_currency` | `upstream_probe:NYS ITS Public Tax Parcels FeatureServer` | **PASS** | HTTP 200, live upstream count=3,827,530 |
| `NYS` | `upstream_currency` | `upstream_probe:Buffalo Rental Registry (Socrata)` | **PASS** | HTTP 200 |
