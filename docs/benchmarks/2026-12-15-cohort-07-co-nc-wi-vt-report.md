# Jurisdiction Optimization Report — `cohort-07-co-nc-wi-vt`

- **Generated At**: `2026-12-15T18:35:18Z`
- **Overall Status**: **PASS** (`40/40` checks passed)
- **Jurisdictions Verified**: `CO, NC, WI, VT`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-12-15 02:36:32.434215+00, businesses=2026-12-15 02:10:08.923629+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 829 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 28 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI/FL=True; DatasetLanding includes MN=True; landing_cache CODE_CASE_DATASET_KEYS includes MN=True |
| `CO` | `data_integrity` | `co_db_volume` | **PASS** | properties=1,704,979 (>=800,000), networks=1,275,304 (>=500,000), registrations=26,870 |
| `CO` | `ui_reality` | `co_stats_matches_postgres` | **PASS** | API stats (1,704,979 lots / 1,275,304 nets) vs DB (1,704,979 lots / 1,275,304 nets) |
| `CO` | `functional` | `co_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `CO` | `untangling` | `co_third_party_exclusion_hygiene` | **PASS** | co_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `CO` | `ui_reality` | `co_network_detail_and_coordinate_reality` | **PASS** | network=network_co_co005-2073-29-4-13-037: props=2123 (unique=2123, expected=2123), coords_checked=2123 (out_of_bounds=0), principal_status=source_listed_person |
| `CO` | `functional` | `co_search_owner_and_network` | **PASS** | /api/co/search?q='TAYLOR MORRISON OF' -> 10 results |
| `CO` | `functional` | `co_property_detail` | **PASS** | /api/co/property/CO087-129714003005 -> HTTP 200 |
| `CO` | `upstream_currency` | `upstream_probe:Colorado OIT Public Parcels FeatureServer` | **PASS** | HTTP 200, live upstream count=2,599,954 |
| `CO` | `upstream_currency` | `upstream_probe:Colorado SOS Business Entities (Socrata)` | **PASS** | HTTP 200 |
| `NC` | `data_integrity` | `nc_db_volume` | **PASS** | properties=3,921,109 (>=1,500,000), networks=2,798,825 (>=900,000), registrations=0 |
| `NC` | `ui_reality` | `nc_stats_matches_postgres` | **PASS** | API stats (3,921,109 lots / 2,798,825 nets) vs DB (3,921,109 lots / 2,798,825 nets) |
| `NC` | `functional` | `nc_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `NC` | `untangling` | `nc_third_party_exclusion_hygiene` | **PASS** | nc_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `NC` | `functional` | `nc_code_cases_ranking` | **PASS** | Top violation network counts=[537, 444, 402, 367, 293], institutional_leaks=0 |
| `NC` | `ui_reality` | `nc_network_detail_and_coordinate_reality` | **PASS** | network=network_nc_nc-37183_1721172634: props=5695 (unique=5695, expected=5695), coords_checked=5695 (out_of_bounds=0), principal_status=source_listed_person |
| `NC` | `functional` | `nc_search_owner_and_network` | **PASS** | /api/nc/search?q='HOME SFR BORROWER' -> 10 results |
| `NC` | `functional` | `nc_property_detail` | **PASS** | /api/nc/property/NC-37101_166809-16-1931 -> HTTP 200 |
| `NC` | `upstream_currency` | `upstream_probe:NC OneMap Statewide Parcels FeatureServer` | **PASS** | HTTP 200, live upstream count=435,379 |
| `WI` | `data_integrity` | `wi_db_volume` | **PASS** | properties=2,197,909 (>=1,800,000), networks=1,715,191 (>=1,200,000), registrations=0 |
| `WI` | `ui_reality` | `wi_stats_matches_postgres` | **PASS** | API stats (2,197,909 lots / 1,715,191 nets) vs DB (2,197,909 lots / 1,715,191 nets) |
| `WI` | `functional` | `wi_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `WI` | `untangling` | `wi_third_party_exclusion_hygiene` | **PASS** | wi_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `WI` | `ui_reality` | `wi_network_detail_and_coordinate_reality` | **PASS** | network=network_wi_wi-0791850564100: props=773 (unique=773, expected=773), coords_checked=773 (out_of_bounds=0), principal_status=unresolved_entity |
| `WI` | `functional` | `wi_search_owner_and_network` | **PASS** | /api/wi/search?q='BERRADA PROPERTIES' -> 10 results |
| `WI` | `functional` | `wi_property_detail` | **PASS** | /api/wi/property/WI-0791790051000 -> HTTP 200 |
| `WI` | `upstream_currency` | `upstream_probe:Wisconsin SCO/DOA Statewide Parcels` | **PASS** | HTTP 200, live upstream count=3,574,646 |
| `VT` | `data_integrity` | `vt_db_volume` | **PASS** | properties=244,893 (>=200,000), networks=202,648 (>=150,000), registrations=0 |
| `VT` | `ui_reality` | `vt_stats_matches_postgres` | **PASS** | API stats (244,893 lots / 202,648 nets) vs DB (244,893 lots / 202,648 nets) |
| `VT` | `functional` | `vt_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `VT` | `untangling` | `vt_third_party_exclusion_hygiene` | **PASS** | vt_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `VT` | `ui_reality` | `vt_network_detail_and_coordinate_reality` | **PASS** | network=network_vt_vt-540-170-15418: props=161 (unique=161, expected=161), coords_checked=161 (out_of_bounds=0), principal_status=source_listed_person |
| `VT` | `functional` | `vt_search_owner_and_network` | **PASS** | /api/vt/search?q='CHAMPLAIN HOUSING' -> 10 results |
| `VT` | `functional` | `vt_property_detail` | **PASS** | /api/vt/property/VT-774-246-10295 -> HTTP 200 |
| `VT` | `upstream_currency` | `upstream_probe:Vermont VCGI Statewide Grand List Parcels` | **PASS** | HTTP 200, live upstream count=344,208 |
