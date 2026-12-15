# Jurisdiction Optimization Report — `cohort-05-philly-chicago-ct-muni-b`

- **Generated At**: `2026-12-12T11:51:02Z`
- **Overall Status**: **PASS** (`39/39` checks passed)
- **Jurisdictions Verified**: `PHILADELPHIA, CHICAGO, MA, CT_MUNI_COHORT_B`
- **Self-Heal Actions Executed**: `0`

## 1. Self-Healing & Upstream Pipeline Actions

- No self-healing interventions needed; all target feeds were already healthy.

## 2. Verification Matrix

| Jurisdiction | Category | Check | Status | Details |
|---|---|---|---|---|
| `GLOBAL` | `functional` | `api_health` | **PASS** | GET /api/health -> 200 |
| `GLOBAL` | `functional` | `nginx_proxy_health` | **PASS** | GET http://ctdata_nginx:80/api/health -> 200 |
| `GLOBAL` | `freshness` | `system_freshness_metadata` | **PASS** | principals=2026-12-12 06:07:18.870879+00, businesses=2026-12-12 06:03:16.19797+00 |
| `GLOBAL` | `freshness` | `completeness_matrix_endpoint` | **PASS** | GET /api/completeness returned 829 source rows |
| `GLOBAL` | `untangling` | `network_algorithm_unit_suite` | **PASS** | Ran 28 deterministic normalization/registrar/clustering unit assertions (failures=0) |
| `GLOBAL` | `ui_reality` | `frontend_dataset_contract_alignment` | **PASS** | FreshnessModal includes MIAMI/FL=True; DatasetLanding includes MN=True; landing_cache CODE_CASE_DATASET_KEYS includes MN=True |
| `PHILADELPHIA` | `data_integrity` | `philadelphia_db_volume` | **PASS** | properties=583,705 (>=500,000), networks=390,907 (>=300,000), registrations=97,027 |
| `PHILADELPHIA` | `ui_reality` | `philadelphia_stats_matches_postgres` | **PASS** | API stats (583,705 lots / 390,907 nets) vs DB (583,705 lots / 390,907 nets) |
| `PHILADELPHIA` | `functional` | `philadelphia_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `PHILADELPHIA` | `untangling` | `philadelphia_third_party_exclusion_hygiene` | **PASS** | philadelphia_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `PHILADELPHIA` | `functional` | `philadelphia_code_cases_ranking` | **PASS** | Top violation network counts=[10976, 7391, 6254, 5234, 4452], institutional_leaks=0 |
| `PHILADELPHIA` | `ui_reality` | `philadelphia_network_detail_and_coordinate_reality` | **PASS** | network=network_philadelphia_151067410: props=962 (unique=962, expected=962), coords_checked=962 (out_of_bounds=0), principal_status=source_listed_person |
| `PHILADELPHIA` | `functional` | `philadelphia_search_owner_and_network` | **PASS** | /api/philadelphia/search?q='PHILADELPHIA LOTUS' -> 10 results |
| `PHILADELPHIA` | `functional` | `philadelphia_property_detail` | **PASS** | /api/philadelphia/property/881004910 -> HTTP 200 |
| `PHILADELPHIA` | `upstream_currency` | `upstream_probe:Philadelphia Carto OPA Properties` | **PASS** | HTTP 200 |
| `PHILADELPHIA` | `upstream_currency` | `upstream_probe:Philadelphia Carto L&I Rental Licenses` | **PASS** | HTTP 200 |
| `CHICAGO` | `data_integrity` | `chicago_db_volume` | **PASS** | properties=883,085 (>=850,000), networks=560,378 (>=400,000), registrations=0 |
| `CHICAGO` | `ui_reality` | `chicago_stats_matches_postgres` | **PASS** | API stats (883,085 lots / 560,378 nets) vs DB (883,085 lots / 560,378 nets) |
| `CHICAGO` | `functional` | `chicago_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `CHICAGO` | `untangling` | `chicago_third_party_exclusion_hygiene` | **PASS** | chicago_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `CHICAGO` | `ui_reality` | `chicago_network_detail_and_coordinate_reality` | **PASS** | network=network_chicago_14334140441221: props=523 (unique=523, expected=523), coords_checked=523 (out_of_bounds=0), principal_status=source_listed_person |
| `CHICAGO` | `functional` | `chicago_search_owner_and_network` | **PASS** | /api/chicago/search?q='STRATEGIC 2625 LLC' -> 10 results |
| `CHICAGO` | `functional` | `chicago_property_detail` | **PASS** | /api/chicago/property/14334140441136 -> HTTP 200 |
| `CHICAGO` | `upstream_currency` | `upstream_probe:Cook County Assessor Parcel Addresses (3723-97qp)` | **PASS** | HTTP 200 |
| `CHICAGO` | `upstream_currency` | `upstream_probe:Cook County Assessor Parcel Universe (pabr-t5kh)` | **PASS** | HTTP 200 |
| `MA` | `data_integrity` | `ma_db_volume` | **PASS** | properties=2,268,117 (>=2,000,000), networks=1,699,949 (>=1,200,000), registrations=0 |
| `MA` | `ui_reality` | `ma_stats_matches_postgres` | **PASS** | API stats (2,268,117 lots / 1,699,949 nets) vs DB (2,268,117 lots / 1,699,949 nets) |
| `MA` | `functional` | `ma_top_networks_and_institutional_filter` | **PASS** | Top private networks=15, institutional_leaks=0, unit_contract_ok=True |
| `MA` | `untangling` | `ma_third_party_exclusion_hygiene` | **PASS** | ma_networks 3rd-party bank/servicer/RA/institution leaks=0 (expected 0) |
| `MA` | `functional` | `ma_code_cases_ranking` | **PASS** | Top violation network counts=[13903, 7340, 6615, 5812, 4106], institutional_leaks=0 |
| `MA` | `ui_reality` | `ma_network_detail_and_coordinate_reality` | **PASS** | network=network_ma_m165-116_717_707: props=1113 (unique=1113, expected=1113), coords_checked=1085 (out_of_bounds=0), principal_status=source_listed_person |
| `MA` | `functional` | `ma_search_owner_and_network` | **PASS** | /api/ma/search?q='27 JACKSON LIMITED' -> 10 results |
| `MA` | `functional` | `ma_property_detail` | **PASS** | /api/ma/property/M229-074-065A -> HTTP 200 |
| `MA` | `upstream_currency` | `upstream_probe:MassGIS Level 3 Property Tax Parcels FeatureServer` | **PASS** | HTTP 200, live upstream count=2,560,119 |
| `CT_MUNI_COHORT_B` | `freshness` | `ct_muni_cohort_b_no_stuck_running_locks` | **PASS** | Audited 8 CT towns (WATERBURY, DANBURY, WEST HARTFORD, CROMWELL, EAST HAMPTON, WINDSOR, MERIDEN, NEW BRITAIN); stuck_running=[] |
| `CT_MUNI_COHORT_B` | `functional` | `ct_muni_insights:WATERBURY` | **PASS** | GET /api/insights?city=WATERBURY -> HTTP 200 |
| `CT_MUNI_COHORT_B` | `functional` | `ct_muni_insights:DANBURY` | **PASS** | GET /api/insights?city=DANBURY -> HTTP 200 |
| `CT_MUNI_COHORT_B` | `functional` | `ct_muni_insights:WEST HARTFORD` | **PASS** | GET /api/insights?city=WEST HARTFORD -> HTTP 200 |
| `CT_MUNI_COHORT_B` | `functional` | `ct_muni_insights:CROMWELL` | **PASS** | GET /api/insights?city=CROMWELL -> HTTP 200 |
