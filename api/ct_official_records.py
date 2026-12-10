"""
Official Connecticut source-record resolution and live municipal tax-bill PDF lookup.

Handles:
1. Direct parcel deep-links where the municipal platform supports stable URLs
   (73 live VGSI towns, MapXpress, PropertyRecordCards with uniqueid, MapGeo
   `?previewId=`, Hartford Assessor, West Hartford CityView).
2. Migrated / search-only platforms where direct parcel URLs are impossible or
   redirect to a blank search form (e.g., the 6 CT towns migrated from VGSI to
   ActDataScout: West Hartford, Berlin, Norwalk, New Hartford, Kent, Sharon;
   plus AxisGIS / Tighe & Bond / PropertyRecordCards SearchMaster), returning
   explicit guided search instructions and a 1-click copy key.
3. Live official municipal Real Estate Tax Bill PDF streaming from
   `https://www.mytaxbill.org` (which uses ephemeral JSESSIONID cookies that
   cannot be deep-linked statically) via `/api/properties/{id}/official-tax-bill`.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlparse

import requests
from bs4 import BeautifulSoup

from api.municipal_config import MUNICIPAL_DATA_SOURCES

logger = logging.getLogger(__name__)

# 6 CT towns on VGSI's index that now redirect to ActDataScout (where ?pid=
# drops the user onto an empty search form instead of the parcel card).
ACTDATASCOUT_TOWNS: Dict[str, str] = {
    "BERLIN": "https://www.actdatascout.com/RealProperty/Connecticut/Berlin",
    "KENT": "https://www.actdatascout.com/RealProperty/Connecticut/Kent",
    "NEW HARTFORD": "https://www.actdatascout.com/RealProperty/Connecticut/NewHartford",
    "NORWALK": "https://www.actdatascout.com/RealProperty/Connecticut/Norwalk",
    "SHARON": "https://www.actdatascout.com/RealProperty/Connecticut/Sharon",
    "WEST HARTFORD": "https://www.actdatascout.com/RealProperty/Connecticut/WestHartford",
}

# Legacy gis.vgsi.com/<slug>/ paths that either redirect to ActDataScout or HTTP 404.
DEAD_OR_MIGRATED_VGSI_SLUGS = {
    "avonct",
    "berlinct",
    "bloomfieldct",
    "kentct",
    "lebanonct",
    "lymect",
    "mansfieldct",
    "newhartfordct",
    "norwalkct",
    "sharonct",
    "stoningtonct",
    "westhartfordct",
    "westhavenct",
    "wethersfieldct",
    "windhamct",
}

# Verified live MapGeo municipal GIS portals supporting `?previewId=<parcel_link_id>`.
MAPGEO_TOWNS: Dict[str, str] = {
    "BLOOMFIELD": "bloomfieldct.mapgeo.io",
    "CROMWELL": "cromwellct.mapgeo.io",
    "LYME": "lymect.mapgeo.io",
    "WEST HARTFORD": "westhartfordct.mapgeo.io",
    "WETHERSFIELD": "wethersfieldct.mapgeo.io",
}

# Towns hosted on AxisGIS interactive parcel viewers.
AXISGIS_TOWNS: Dict[str, str] = {
    "LEBANON": "https://next.axisgis.com/LebanonCT/",
    "MANSFIELD": "https://next.axisgis.com/MansfieldCT/",
    "STONINGTON": "https://next.axisgis.com/StoningtonCT/",
    "WINDHAM": "https://next.axisgis.com/WindhamCT/",
}

# Verified CT municipalities publishing official Real Estate tax bill PDFs on mytaxbill.org.
MYTAXBILL_TOWNS: Dict[str, str] = {
    "BERLIN": "berlin",
    "BLOOMFIELD": "bloomfield",
    "BRIDGEPORT": "bridgeport",
    "BRISTOL": "bristol",
    "CLINTON": "clinton",
    "CROMWELL": "cromwell",
    "DANBURY": "danbury",
    "EAST HAMPTON": "easthampton",
    "EAST HARTFORD": "easthartford",
    "EAST HAVEN": "easthaven",
    "ENFIELD": "enfield",
    "ESSEX": "essex",
    "FAIRFIELD": "fairfield",
    "FARMINGTON": "farmington",
    "GLASTONBURY": "glastonbury",
    "GREENWICH": "greenwich",
    "GROTON": "groton",
    "GUILFORD": "guilford",
    "HAMDEN": "hamden",
    "HARTFORD": "hartford",
    "KENT": "kent",
    "LEBANON": "lebanon",
    "MANCHESTER": "manchester",
    "MANSFIELD": "mansfield",
    "MERIDEN": "meriden",
    "MIDDLETOWN": "middletown",
    "NEW BRITAIN": "newbritain",
    "NEW CANAAN": "newcanaan",
    "NEW HARTFORD": "newhartford",
    "NEW HAVEN": "newhaven",
    "NEWINGTON": "newington",
    "NEWTOWN": "newtown",
    "NORWALK": "norwalk",
    "NORWICH": "norwich",
    "OLD LYME": "oldlyme",
    "OLD SAYBROOK": "oldsaybrook",
    "PLAINVILLE": "plainville",
    "RIDGEFIELD": "ridgefield",
    "ROCKY HILL": "rockyhill",
    "SHARON": "sharon",
    "SHELTON": "shelton",
    "SIMSBURY": "simsbury",
    "STAMFORD": "stamford",
    "STONINGTON": "stonington",
    "STRATFORD": "stratford",
    "SUFFIELD": "suffield",
    "TORRINGTON": "torrington",
    "VERNON": "vernon",
    "WALLINGFORD": "wallingford",
    "WATERBURY": "waterbury",
    "WATERTOWN": "watertown",
    "WEST HARTFORD": "westhartford",
    "WEST HAVEN": "westhaven",
    "WESTPORT": "westport",
    "WETHERSFIELD": "wethersfield",
    "WILTON": "wilton",
    "WINDHAM": "windham",
    "WINDSOR": "windsor",
    "WINDSOR LOCKS": "windsorlocks",
}

_MAPXPRESS_PHOTO_RE = re.compile(
    r"https?://([^/]+\.mapxpress\.net)/AGS_MAP/bldgphotos/([A-Za-z0-9_-]+?)-\d+\.[A-Za-z0-9]+",
    re.IGNORECASE,
)


def is_usable_vgsi_parcel_url(url: Optional[str]) -> bool:
    """Return True only if `url` is a live VGSI parcel URL (not migrated to ActDataScout or 404)."""
    if not url or not isinstance(url, str):
        return False
    trimmed = url.strip()
    if not trimmed.lower().startswith(("http://", "https://")):
        return False
    parsed = urlparse(trimmed)
    host = (parsed.netloc or "").lower()
    if "vgsi.com" not in host:
        return True
    if "images.vgsi.com" in host or "/photos/" in (parsed.path or "").lower():
        return False
    parts = [seg.lower() for seg in (parsed.path or "").split("/") if seg]
    if not parts:
        return False
    town_slug = parts[0]
    if town_slug in DEAD_OR_MIGRATED_VGSI_SLUGS:
        return False
    return True


def _clean_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _title_town(city_upper: str) -> str:
    return city_upper.title() if city_upper else "Municipal"


def resolve_ct_official_records(p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Build an ordered list of official municipal & state source links for a CT parcel row.
    Direct parcel records & downloadable official PDFs come first; guided search portals
    include explicit copy-paste instructions when a platform blocks direct parcel URLs.
    """
    records: List[Dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _add(item: Dict[str, Any]) -> None:
        url = _clean_str(item.get("url"))
        if not url or url in seen_urls:
            return
        seen_urls.add(url)
        records.append(item)

    prop_id = p.get("id")
    city_raw = _clean_str(p.get("property_city") or p.get("city"))
    city_upper = city_raw.upper()
    town_label = _title_town(city_upper)
    address = _clean_str(p.get("location") or p.get("address"))
    cama_link = _clean_str(p.get("cama_site_link"))
    raw_link = _clean_str(p.get("link"))
    acct = _clean_str(p.get("account_number"))
    serial = _clean_str(p.get("serial_number"))
    photo_url = _clean_str(p.get("building_photo") or p.get("image_url"))
    muni_cfg = MUNICIPAL_DATA_SOURCES.get(city_upper, {})
    muni_type = muni_cfg.get("type", "")

    # 1. Direct CAMA URL when verified live (e.g. 73 live VGSI towns, MapXpress, PropertyRecordCards)
    if cama_link.lower().startswith(("http://", "https://")) and is_usable_vgsi_parcel_url(cama_link):
        host = (urlparse(cama_link).netloc or "").lower()
        platform = "Vision Appraisal" if "vgsi.com" in host else (
            "MapXpress" if "mapxpress.net" in host else (
                "PropertyRecordCards" if "propertyrecordcards.com" in host else "Municipal Assessor"
            )
        )
        _add({
            "id": "direct_cama_card",
            "kind": "direct",
            "label": f"{town_label} Assessor Parcel Card ({platform})",
            "subtitle": "Direct link to the official municipal CAMA property record card",
            "url": cama_link,
            "is_direct": True,
        })

    # 2. Construct direct CAMA link from non-URL identifiers where supported
    if city_upper == "HARTFORD":
        if acct:
            _add({
                "id": "hartford_assessor_summary",
                "kind": "direct",
                "label": f"Hartford Assessor Property Card (Acct #{acct})",
                "subtitle": "Official City of Hartford Assessor parcel summary & valuation card",
                "url": f"http://assessor1.hartford.gov/Summary.asp?AccountNumber={quote(acct)}",
                "is_direct": True,
            })
        if raw_link and not raw_link.lower().startswith("http"):
            formatted_pid = (
                f"{raw_link[:3]}-{raw_link[3:6]}-{raw_link[6:]}"
                if len(raw_link) == 9 and "-" not in raw_link
                else raw_link
            )
            _add({
                "id": "hartford_assessor_parcel",
                "kind": "direct",
                "label": f"Hartford Assessor Parcel Lookup ({formatted_pid})",
                "subtitle": "Official City of Hartford Assessor parcel search results",
                "url": f"http://assessor1.hartford.gov/SearchResults.asp?SearchParcel={quote(formatted_pid)}&SearchSubmitted=yes&cmdGo=Go",
                "is_direct": True,
            })

    if city_upper == "NEW HAVEN" and cama_link and "-" in cama_link and not cama_link.lower().startswith("http"):
        nh_pid = cama_link.split("-", 1)[1].strip()
        if nh_pid:
            _add({
                "id": "newhaven_vgsi_card",
                "kind": "direct",
                "label": "New Haven Assessor Parcel Card (Vision)",
                "subtitle": f"Direct Vision Government Solutions parcel record (PID {nh_pid})",
                "url": f"https://gis.vgsi.com/newhavenct/Parcel.aspx?Pid={quote(nh_pid)}",
                "is_direct": True,
            })

    # Derive direct MapXpress parcel card from photo URL or account_number/link if cama_site_link was empty
    if muni_type == "MAPXPRESS" or ".mapxpress.net" in photo_url.lower():
        mx_domain = muni_cfg.get("domain")
        id_param = muni_cfg.get("id_param", "UNIQUE_ID")
        mx_uid = acct or serial
        m_photo = _MAPXPRESS_PHOTO_RE.search(photo_url)
        if m_photo:
            mx_domain = mx_domain or m_photo.group(1)
            mx_uid = mx_uid or m_photo.group(2)
        if mx_domain and mx_uid:
            _add({
                "id": "mapxpress_direct_card",
                "kind": "direct",
                "label": f"{town_label} Assessor Property Card (MapXpress)",
                "subtitle": f"Direct municipal CAMA parcel detail ({id_param}={mx_uid})",
                "url": f"https://{mx_domain}/PAGES/detail.asp?{id_param}={quote(mx_uid)}",
                "is_direct": True,
            })
        elif mx_domain:
            copy_key = address or raw_link or acct
            _add({
                "id": "mapxpress_search_portal",
                "kind": "search_portal",
                "label": f"{town_label} GIS & Assessor Search (MapXpress)",
                "subtitle": "Official municipal parcel search portal",
                "url": f"https://{mx_domain}/",
                "is_direct": False,
                "copy_value": copy_key,
                "copy_label": "Address" if address else "Parcel ID",
                "search_hint": (
                    f"Direct parcel ID was not published in the state roll. Copy \"{copy_key}\" "
                    f"and paste it into the {town_label} MapXpress property search box."
                ) if copy_key else f"Search by street address on the {town_label} MapXpress portal.",
            })

    # PropertyRecordCards direct card (when uniqueid/account_number is known) or guided SearchMaster
    if muni_type == "PROPERTYRECORDCARDS":
        towncode = _clean_str(muni_cfg.get("towncode"))
        path_prefix = _clean_str(muni_cfg.get("path_prefix"))
        if towncode:
            if acct and not cama_link.lower().startswith("http"):
                _add({
                    "id": "prc_direct_card",
                    "kind": "direct",
                    "label": f"{town_label} Assessor Property Card",
                    "subtitle": f"Direct municipal PropertyRecordCards record (ID {acct})",
                    "url": f"https://www.propertyrecordcards.com{path_prefix}/propertyresults.aspx?towncode={quote(towncode)}&uniqueid={quote(acct)}",
                    "is_direct": True,
                })
            elif not any(r.get("is_direct") for r in records):
                copy_key = address or raw_link
                _add({
                    "id": "prc_search_portal",
                    "kind": "search_portal",
                    "label": f"{town_label} Assessor Field Card Search",
                    "subtitle": "Official municipal PropertyRecordCards search portal",
                    "url": f"https://www.propertyrecordcards.com{path_prefix}/SearchMaster.aspx?towncode={quote(towncode)}",
                    "is_direct": False,
                    "copy_value": copy_key,
                    "copy_label": "Street Address" if address else "Parcel ID",
                    "search_hint": (
                        f"PropertyRecordCards requires a session search when Unique ID is not in the state GIS layer. "
                        f"Enter street number & name for \"{copy_key}\" on the search form."
                    ) if copy_key else f"Enter the street number and street name on {town_label}'s SearchMaster page.",
                })

    # 3. Direct MapGeo Municipal GIS Parcel Card (`?previewId=<link>`)
    mapgeo_domain = MAPGEO_TOWNS.get(city_upper) or (
        muni_cfg.get("domain") if muni_type == "MAPGEO" else None
    )
    if mapgeo_domain:
        if raw_link and not raw_link.lower().startswith("http"):
            _add({
                "id": "mapgeo_parcel_card",
                "kind": "direct",
                "label": f"{town_label} Official GIS Parcel Record (MapGeo)",
                "subtitle": "Opens this exact parcel's official town GIS card, deed book/page & tax map PDFs",
                "url": f"https://{mapgeo_domain}/datasets/properties?previewId={quote(raw_link)}",
                "is_direct": True,
            })
        else:
            _add({
                "id": "mapgeo_portal",
                "kind": "search_portal",
                "label": f"{town_label} Official GIS Portal (MapGeo)",
                "subtitle": "Official municipal GIS parcel & tax map viewer",
                "url": f"https://{mapgeo_domain}/",
                "is_direct": False,
                "copy_value": address,
                "copy_label": "Street Address",
                "search_hint": (
                    f"Paste \"{address}\" into the MapGeo search bar at top-left to open this parcel."
                    if address else f"Search by address in the {town_label} MapGeo viewer."
                ),
            })

    # West Hartford CityView Property & Permits deep-link (`PRO|<tokens>`)
    if city_upper == "WEST HARTFORD" and raw_link and not raw_link.lower().startswith("http"):
        tokens = [tok for tok in raw_link.split() if tok]
        if len(tokens) >= 3:
            cv_code = "|".join(["PRO", *tokens])
            _add({
                "id": "westhartford_cityview",
                "kind": "direct",
                "label": "West Hartford CityView Property & Permits Record",
                "subtitle": f"Direct Town of West Hartford CityView parcel dossier ({cv_code})",
                "url": f"https://cv.westhartfordct.gov/CityViewPortal/Property/PropertyReview?searchKey=code&searchValue={quote(cv_code, safe='|')}",
                "is_direct": True,
            })

    # 4. Live Downloadable / Viewable Official Municipal Tax Bill PDF (MyTaxBill towns)
    if city_upper in MYTAXBILL_TOWNS and prop_id and address:
        _add({
            "id": "official_tax_bill_pdf",
            "kind": "pdf",
            "label": f"View / Download Official {town_label} Tax Bill (PDF)",
            "subtitle": "Fetches the certified municipal Real Estate tax & assessment bill PDF directly",
            "url": f"/api/properties/{prop_id}/official-tax-bill",
            "is_direct": True,
        })

    # 5. Guided Search Portals for ActDataScout & AxisGIS towns (where direct parcel URLs are blocked)
    if city_upper in ACTDATASCOUT_TOWNS:
        ads_url = ACTDATASCOUT_TOWNS[city_upper]
        copy_key = address or raw_link
        _add({
            "id": "actdatascout_search_portal",
            "kind": "search_portal",
            "label": f"{town_label} Assessor Field Card Search (ActDataScout)",
            "subtitle": "Migrated from Vision (VGSI) — search-only assessor database",
            "url": ads_url,
            "is_direct": False,
            "copy_value": copy_key,
            "copy_label": "Street Address" if address else "Parcel ID",
            "search_hint": (
                f"{town_label} migrated its Vision (VGSI) database to ActDataScout, which blocks direct parcel URLs. "
                f"Click Copy (or click this card to auto-copy \"{copy_key}\"), then paste into the Street Address search box."
            ) if copy_key else (
                f"{town_label} migrated from Vision (VGSI) to ActDataScout, which requires searching on the portal page."
            ),
        })

    if city_upper in AXISGIS_TOWNS:
        copy_key = address or raw_link
        _add({
            "id": "axisgis_portal",
            "kind": "search_portal",
            "label": f"{town_label} Official GIS Parcel Viewer (AxisGIS)",
            "subtitle": "Interactive municipal tax map & assessor property card viewer",
            "url": AXISGIS_TOWNS[city_upper],
            "is_direct": False,
            "copy_value": copy_key,
            "copy_label": "Street Address" if address else "Parcel ID",
            "search_hint": (
                f"AxisGIS does not expose static parcel URLs. Copy \"{copy_key}\" and paste it into the AxisGIS search box to view/download the parcel PDF card."
                if copy_key else f"Search for this property in the {town_label} AxisGIS search bar."
            ),
        })

    if city_upper == "AVON":
        copy_key = address or raw_link
        _add({
            "id": "avon_gis_portal",
            "kind": "search_portal",
            "label": "Avon Official GIS & Assessor Portal",
            "subtitle": "Town of Avon Tighe & Bond public GIS parcel viewer",
            "url": "https://hosting.tighebond.com/avonct_public/",
            "is_direct": False,
            "copy_value": copy_key,
            "copy_label": "Street Address" if address else "Parcel ID",
            "search_hint": (
                f"Avon retired its old VGSI link. Copy \"{copy_key}\" and paste it into the Avon GIS search bar."
                if copy_key else "Search by address in the Town of Avon public GIS viewer."
            ),
        })

    # 6. Statewide CT OPM 2026 CAMA & Parcel Map centered on exact coordinates
    try:
        lat = float(p.get("latitude")) if p.get("latitude") is not None else None
        lon = float(p.get("longitude")) if p.get("longitude") is not None else None
    except (TypeError, ValueError):
        lat, lon = None, None

    state_url = (
        f"https://geodata.ct.gov/datasets/ctmaps::connecticut-cama-and-parcel-layer/explore?location={lat:.6f},{lon:.6f},18"
        if (lat and lon and lat != 0.0 and lon != 0.0)
        else "https://geodata.ct.gov/datasets/ctmaps::connecticut-cama-and-parcel-layer/explore"
    )
    _add({
        "id": "ct_state_cama_map",
        "kind": "state_gis",
        "label": "CT Official Statewide CAMA & Parcel Layer",
        "subtitle": "Connecticut OPM GIS parcel boundary & CAMA attributes centered on this lot",
        "url": state_url,
        "is_direct": Boolean_direct(lat, lon),
    })

    return records


def Boolean_direct(lat: Optional[float], lon: Optional[float]) -> bool:
    return bool(lat and lon and lat != 0.0 and lon != 0.0)


def _parse_street_num_and_root(address: str) -> Tuple[str, str]:
    """
    Split '62 WETTLESON AVENUE #2' -> ('62', 'WETTLESON').
    Keeps the street root concise so mytaxbill.org matches AVE / AVENUE / LA / LN / ST cleanly.
    """
    cleaned = re.sub(r"\s+(?:#|APT|UNIT|STE|SUITE|FL|RM)\b.*$", "", address.strip(), flags=re.IGNORECASE)
    m = re.match(r"^(\d+(?:-\d+)?[A-Za-z]?)\s+(.+)$", cleaned)
    if not m:
        return "", cleaned.upper()
    num = m.group(1).strip()
    rest = m.group(2).strip().upper()
    # Strip trailing street suffix (AVENUE, AVE, STREET, ST, LANE, LA, ROAD, RD, etc.)
    tokens = rest.split()
    suffixes = {
        "AVE", "AVENUE", "ST", "STREET", "RD", "ROAD", "DR", "DRIVE",
        "LN", "LA", "LANE", "CT", "COURT", "CIR", "CIRCLE", "PL", "PLACE",
        "BLVD", "BOULEVARD", "WAY", "TER", "TERRACE", "PKWY", "PARKWAY",
        "HWY", "HIGHWAY", "TPKE", "TURNPIKE", "EXT", "N", "S", "E", "W",
    }
    while len(tokens) > 1 and tokens[-1].rstrip(".") in suffixes:
        tokens.pop()
    return num, " ".join(tokens)


def _norm_alnum(val: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (val or "").upper())


def fetch_ct_official_tax_bill_pdf(prop_row: Dict[str, Any]) -> Tuple[Optional[bytes], Optional[str], str]:
    """
    Fetch the latest certified municipal Real Estate tax bill PDF from `mytaxbill.org`
    for a CT property row.

    Returns `(pdf_bytes, filename, fallback_portal_url)`.
    If no exact Real Estate PDF bill can be matched, returns `(None, None, fallback_portal_url)`.
    """
    city_upper = _clean_str(prop_row.get("property_city") or prop_row.get("city")).upper()
    town_slug = MYTAXBILL_TOWNS.get(city_upper) or re.sub(r"[^a-z0-9]", "", city_upper.lower())
    home_url = f"https://www.mytaxbill.org/inet/bill/home.do?town={quote(town_slug)}"

    address = _clean_str(prop_row.get("location") or prop_row.get("address"))
    raw_link = _clean_str(prop_row.get("link"))
    owner = _clean_str(prop_row.get("owner"))
    unit = _clean_str(prop_row.get("unit"))

    if not town_slug or not address:
        return None, None, home_url

    street_num, street_root = _parse_street_num_and_root(address)
    if not street_root:
        return None, None, home_url

    sess = requests.Session()
    sess.headers.update({
        "User-Agent": "Mozilla/5.0 (compatible; TheyOwnWhatPublicRecordLink/1.0)",
        "Referer": home_url,
    })

    try:
        r_home = sess.get(home_url, timeout=10)
        if r_home.status_code != 200 or "Please go back to your town" in r_home.text:
            return None, None, home_url

        r_search = sess.post(
            "https://www.mytaxbill.org/inet/bill/search.do",
            data={
                "townName": town_slug,
                "actionType": "Property Location",
                "propertyNumber": street_num,
                "propertyName": street_root,
                "taxYear": "",
                "billType": "1",  # Real Estate
            },
            timeout=12,
        )
        if r_search.status_code != 200:
            return None, None, home_url

        soup = BeautifulSoup(r_search.text, "html.parser")
        norm_link = _norm_alnum(raw_link)
        norm_owner_tokens = [tok for tok in re.split(r"[^A-Z0-9]+", owner.upper()) if len(tok) >= 3]
        norm_unit = _norm_alnum(unit)

        candidates: List[Tuple[Tuple[int, int, int, int], str, int]] = []
        for tr in soup.find_all("tr"):
            a_tag = tr.find("a", href=lambda h: h and "/inet/tax/pdf?" in h)
            if not a_tag:
                continue
            href = a_tag["href"].replace("&amp;", "&").strip()
            if "btype=1" not in href:
                continue
            m_year = re.search(r"byear=(\d{4})", href)
            byear = int(m_year.group(1)) if m_year else 0
            row_text = " ".join(td.get_text(" ", strip=True) for td in tr.find_all("td")).upper()
            row_alnum = _norm_alnum(row_text)

            # Score match accuracy so multi-unit streets pick the exact parcel
            exact_link_hit = 1 if (norm_link and len(norm_link) >= 5 and norm_link in row_alnum) else 0
            unit_hit = 1 if (norm_unit and norm_unit in row_alnum) else 0
            owner_hit = 1 if any(tok in row_text for tok in norm_owner_tokens[:2]) else 0
            street_num_hit = 1 if (not street_num or re.search(rf"\b{re.escape(street_num.upper())}\b", row_text)) else 0
            if not street_num_hit and not exact_link_hit:
                continue

            score = (exact_link_hit, unit_hit, byear, owner_hit)
            candidates.append((score, href, byear))

        if not candidates:
            return None, None, home_url

        candidates.sort(key=lambda item: item[0], reverse=True)
        best_href = candidates[0][1]
        best_year = candidates[0][2]
        pdf_url = best_href if best_href.startswith("http") else f"https://www.mytaxbill.org{best_href}"

        r_pdf = sess.get(pdf_url, timeout=15)
        if r_pdf.status_code == 200 and r_pdf.content.startswith(b"%PDF"):
            safe_addr = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{city_upper}_{address}_{best_year}_tax_bill").strip("_")
            return r_pdf.content, f"{safe_addr}.pdf", home_url
    except Exception as exc:
        logger.warning("Official tax bill fetch failed for %s (%s): %s", address, city_upper, exc)

    return None, None, home_url
