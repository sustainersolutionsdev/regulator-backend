"""
core/locations.py - v0.13.0 (Dec 2026): Region, State and Country as lists.

Decision register v1.9, note on DL-14, and the Business Owner's November
feedback (16b, 19, 25b, 27a; 7, 21):
  - Region is a list of continents: North America, South America, Europe,
    Asia, Africa, or Other with a typed name. Several may be chosen.
  - State is its own list (the 50 states plus DC), used only when the
    countries include the United States.
  - Country is a list from the standard country list. The United States
    shows as "USA".

Stored and sent as `regions`, `states` and `countries` (lists of text). An
"Other" region is stored as its typed name: any entry that is not one of
the five continents is an Other region.

Records written before v0.13.0 have `region` and `country` (single texts).
tools/migrate_regions_v013.py converts them; until a record is converted,
the *_of() readers below convert on the fly with the same mapping, so a
state such as California never shows as a region.

Pure functions: no Firestore, so tests need nothing.

Keep COUNTRIES and US_STATES the same as the web app's
src/constants/countryList.js and src/constants/regions.js.
"""
from __future__ import annotations

import re
import unicodedata

CONTINENTS = ["North America", "South America", "Europe", "Asia", "Africa"]
OTHER = "Other"

US_STATES = [
    "Alabama", "Alaska", "Arizona", "Arkansas", "California", "Colorado", "Connecticut", "Delaware",
    "District of Columbia", "Florida", "Georgia", "Hawaii", "Idaho", "Illinois", "Indiana", "Iowa", "Kansas",
    "Kentucky", "Louisiana", "Maine", "Maryland", "Massachusetts", "Michigan", "Minnesota", "Mississippi",
    "Missouri", "Montana", "Nebraska", "Nevada", "New Hampshire", "New Jersey", "New Mexico", "New York",
    "North Carolina", "North Dakota", "Ohio", "Oklahoma", "Oregon", "Pennsylvania", "Rhode Island",
    "South Carolina", "South Dakota", "Tennessee", "Texas", "Utah", "Vermont", "Virginia", "Washington",
    "West Virginia", "Wisconsin", "Wyoming",
]
STATE_CODES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts",
    "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana",
    "NE": "Nebraska", "NV": "Nevada", "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico",
    "NY": "New York", "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota",
    "TN": "Tennessee", "TX": "Texas", "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington",
    "WV": "West Virginia", "WI": "Wisconsin", "WY": "Wyoming",
}

USA = "USA"

# (flag code, name): ISO 3166 countries plus the European Union, names as
# English browsers show them, except the United States ("USA").
COUNTRIES = [
    ("af", "Afghanistan"), ("ax", "Åland Islands"), ("al", "Albania"), ("dz", "Algeria"),
    ("as", "American Samoa"), ("ad", "Andorra"), ("ao", "Angola"), ("ai", "Anguilla"), ("aq", "Antarctica"),
    ("ag", "Antigua & Barbuda"), ("ar", "Argentina"), ("am", "Armenia"), ("aw", "Aruba"),
    ("au", "Australia"), ("at", "Austria"), ("az", "Azerbaijan"), ("bs", "Bahamas"), ("bh", "Bahrain"),
    ("bd", "Bangladesh"), ("bb", "Barbados"), ("by", "Belarus"), ("be", "Belgium"), ("bz", "Belize"),
    ("bj", "Benin"), ("bm", "Bermuda"), ("bt", "Bhutan"), ("bo", "Bolivia"), ("ba", "Bosnia & Herzegovina"),
    ("bw", "Botswana"), ("bv", "Bouvet Island"), ("br", "Brazil"), ("io", "British Indian Ocean Territory"),
    ("vg", "British Virgin Islands"), ("bn", "Brunei"), ("bg", "Bulgaria"), ("bf", "Burkina Faso"),
    ("bi", "Burundi"), ("kh", "Cambodia"), ("cm", "Cameroon"), ("ca", "Canada"), ("cv", "Cape Verde"),
    ("bq", "Caribbean Netherlands"), ("ky", "Cayman Islands"), ("cf", "Central African Republic"),
    ("td", "Chad"), ("cl", "Chile"), ("cn", "China"), ("cx", "Christmas Island"),
    ("cc", "Cocos (Keeling) Islands"), ("co", "Colombia"), ("km", "Comoros"), ("cg", "Congo - Brazzaville"),
    ("cd", "Congo - Kinshasa"), ("ck", "Cook Islands"), ("cr", "Costa Rica"), ("ci", "Côte d’Ivoire"),
    ("hr", "Croatia"), ("cu", "Cuba"), ("cw", "Curaçao"), ("cy", "Cyprus"), ("cz", "Czechia"),
    ("dk", "Denmark"), ("dj", "Djibouti"), ("dm", "Dominica"), ("do", "Dominican Republic"),
    ("ec", "Ecuador"), ("eg", "Egypt"), ("sv", "El Salvador"), ("gq", "Equatorial Guinea"),
    ("er", "Eritrea"), ("ee", "Estonia"), ("sz", "Eswatini"), ("et", "Ethiopia"), ("eu", "European Union"),
    ("fk", "Falkland Islands"), ("fo", "Faroe Islands"), ("fj", "Fiji"), ("fi", "Finland"), ("fr", "France"),
    ("gf", "French Guiana"), ("pf", "French Polynesia"), ("tf", "French Southern Territories"),
    ("ga", "Gabon"), ("gm", "Gambia"), ("ge", "Georgia"), ("de", "Germany"), ("gh", "Ghana"),
    ("gi", "Gibraltar"), ("gr", "Greece"), ("gl", "Greenland"), ("gd", "Grenada"), ("gp", "Guadeloupe"),
    ("gu", "Guam"), ("gt", "Guatemala"), ("gg", "Guernsey"), ("gn", "Guinea"), ("gw", "Guinea-Bissau"),
    ("gy", "Guyana"), ("ht", "Haiti"), ("hm", "Heard & McDonald Islands"), ("hn", "Honduras"),
    ("hk", "Hong Kong"), ("hu", "Hungary"), ("is", "Iceland"), ("in", "India"), ("id", "Indonesia"),
    ("ir", "Iran"), ("iq", "Iraq"), ("ie", "Ireland"), ("im", "Isle of Man"), ("il", "Israel"),
    ("it", "Italy"), ("jm", "Jamaica"), ("jp", "Japan"), ("je", "Jersey"), ("jo", "Jordan"),
    ("kz", "Kazakhstan"), ("ke", "Kenya"), ("ki", "Kiribati"), ("xk", "Kosovo"), ("kw", "Kuwait"),
    ("kg", "Kyrgyzstan"), ("la", "Laos"), ("lv", "Latvia"), ("lb", "Lebanon"), ("ls", "Lesotho"),
    ("lr", "Liberia"), ("ly", "Libya"), ("li", "Liechtenstein"), ("lt", "Lithuania"), ("lu", "Luxembourg"),
    ("mo", "Macao"), ("mg", "Madagascar"), ("mw", "Malawi"), ("my", "Malaysia"), ("mv", "Maldives"),
    ("ml", "Mali"), ("mt", "Malta"), ("mh", "Marshall Islands"), ("mq", "Martinique"), ("mr", "Mauritania"),
    ("mu", "Mauritius"), ("yt", "Mayotte"), ("mx", "Mexico"), ("fm", "Micronesia"), ("md", "Moldova"),
    ("mc", "Monaco"), ("mn", "Mongolia"), ("me", "Montenegro"), ("ms", "Montserrat"), ("ma", "Morocco"),
    ("mz", "Mozambique"), ("mm", "Myanmar"), ("na", "Namibia"), ("nr", "Nauru"), ("np", "Nepal"),
    ("nl", "Netherlands"), ("nc", "New Caledonia"), ("nz", "New Zealand"), ("ni", "Nicaragua"),
    ("ne", "Niger"), ("ng", "Nigeria"), ("nu", "Niue"), ("nf", "Norfolk Island"), ("kp", "North Korea"),
    ("mk", "North Macedonia"), ("mp", "Northern Mariana Islands"), ("no", "Norway"), ("om", "Oman"),
    ("pk", "Pakistan"), ("pw", "Palau"), ("ps", "Palestinian Territories"), ("pa", "Panama"),
    ("pg", "Papua New Guinea"), ("py", "Paraguay"), ("pe", "Peru"), ("ph", "Philippines"),
    ("pn", "Pitcairn Islands"), ("pl", "Poland"), ("pt", "Portugal"), ("pr", "Puerto Rico"), ("qa", "Qatar"),
    ("re", "Réunion"), ("ro", "Romania"), ("ru", "Russia"), ("rw", "Rwanda"), ("ws", "Samoa"),
    ("sm", "San Marino"), ("st", "São Tomé & Príncipe"), ("sa", "Saudi Arabia"), ("sn", "Senegal"),
    ("rs", "Serbia"), ("sc", "Seychelles"), ("sl", "Sierra Leone"), ("sg", "Singapore"),
    ("sx", "Sint Maarten"), ("sk", "Slovakia"), ("si", "Slovenia"), ("sb", "Solomon Islands"),
    ("so", "Somalia"), ("za", "South Africa"), ("gs", "South Georgia & South Sandwich Islands"),
    ("kr", "South Korea"), ("ss", "South Sudan"), ("es", "Spain"), ("lk", "Sri Lanka"),
    ("bl", "St. Barthélemy"), ("sh", "St. Helena"), ("kn", "St. Kitts & Nevis"), ("lc", "St. Lucia"),
    ("mf", "St. Martin"), ("pm", "St. Pierre & Miquelon"), ("vc", "St. Vincent & Grenadines"),
    ("sd", "Sudan"), ("sr", "Suriname"), ("sj", "Svalbard & Jan Mayen"), ("se", "Sweden"),
    ("ch", "Switzerland"), ("sy", "Syria"), ("tw", "Taiwan"), ("tj", "Tajikistan"), ("tz", "Tanzania"),
    ("th", "Thailand"), ("tl", "Timor-Leste"), ("tg", "Togo"), ("tk", "Tokelau"), ("to", "Tonga"),
    ("tt", "Trinidad & Tobago"), ("tn", "Tunisia"), ("tr", "Türkiye"), ("tm", "Turkmenistan"),
    ("tc", "Turks & Caicos Islands"), ("tv", "Tuvalu"), ("um", "U.S. Outlying Islands"),
    ("vi", "U.S. Virgin Islands"), ("ug", "Uganda"), ("ua", "Ukraine"), ("ae", "United Arab Emirates"),
    ("gb", "United Kingdom"), ("uy", "Uruguay"), ("us", "USA"), ("uz", "Uzbekistan"), ("vu", "Vanuatu"),
    ("va", "Vatican City"), ("ve", "Venezuela"), ("vn", "Vietnam"), ("wf", "Wallis & Futuna"),
    ("eh", "Western Sahara"), ("ye", "Yemen"), ("zm", "Zambia"), ("zw", "Zimbabwe"),
]

MAX_ITEMS = 60
MAX_TEXT = 100

# Typed forms people used in the free-text Country field (same as the web
# app's utils/countries.js) -> flag code.
COUNTRY_ALIASES = {
    "usa": "us", "us": "us", "united states": "us", "united states of america": "us", "america": "us",
    "uk": "gb", "united kingdom": "gb", "great britain": "gb", "britain": "gb", "england": "gb",
    "scotland": "gb", "wales": "gb", "northern ireland": "gb",
    "eu": "eu", "european union": "eu", "europe": "eu", "european union member states": "eu",
    "south korea": "kr", "korea": "kr", "republic of korea": "kr", "north korea": "kp",
    "russia": "ru", "russian federation": "ru", "czech republic": "cz", "czechia": "cz",
    "vietnam": "vn", "viet nam": "vn", "taiwan": "tw", "uae": "ae", "united arab emirates": "ae",
    "holland": "nl", "netherlands": "nl", "turkey": "tr", "turkiye": "tr", "hong kong": "hk",
    "macau": "mo", "macao": "mo", "ivory coast": "ci", "burma": "mm", "myanmar": "mm",
    "prc": "cn", "peoples republic of china": "cn", "mainland china": "cn",
}

# Region values used before v0.13.0 -> continents (brief, task 1).
LEGACY_REGIONS = {
    "apj": ["Asia"],
    "asia": ["Asia"],
    "asia pacific": ["Asia"],
    "eu": ["Europe"],
    "emea": ["Europe"],
    "europe": ["Europe"],
    "uk": ["Europe"],
    "north america": ["North America"],
    "latin america": ["South America"],
    "south america": ["South America"],
    "americas": ["North America", "South America"],
    "africa": ["Africa"],
}

_SPLIT = re.compile(r"\s*(?:,|/|;|&|\+|\band\b)\s*", re.I)


def _key(value) -> str:
    """Comparison form: no accents, lower case, no dots, single spaces, no leading 'the'."""
    text = unicodedata.normalize("NFD", str(value if value is not None else ""))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = text.lower().replace(".", "").replace("’", "'").replace("'", "")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"^the\s+", "", text)


_NAME_BY_CODE = {code: name for code, name in COUNTRIES}
_CODE_BY_KEY: dict[str, str] = {}
for _code, _name in COUNTRIES:
    for _variant in (_name, _name.replace("&", "and"), re.sub(r"\s*\(.*\)\s*", " ", _name)):
        _CODE_BY_KEY.setdefault(_key(_variant), _code)
for _alias, _code in COUNTRY_ALIASES.items():
    _CODE_BY_KEY[_key(_alias)] = _code
_STATE_BY_KEY = {_key(s): s for s in US_STATES}
_STATE_BY_KEY.update({_key(code): name for code, name in STATE_CODES.items()})
_STATE_BY_KEY.update({"washington dc": "District of Columbia", "dc": "District of Columbia"})
_CONTINENT_BY_KEY = {_key(c): c for c in CONTINENTS}


def clean_text(value) -> str:
    return " ".join(str(value if value is not None else "").split())


def unique(values) -> list[str]:
    """Trimmed, blanks dropped, repeats dropped (ignoring case), order kept."""
    out, seen = [], set()
    for v in values or []:
        text = clean_text(v)
        if text and text.lower() not in seen:
            seen.add(text.lower())
            out.append(text)
    return out


# --- One value -------------------------------------------------------------------

def country_name(value) -> str | None:
    """A country name, code or common short form -> its name on the list, or None."""
    key = _key(value)
    if not key:
        return None
    code = _CODE_BY_KEY.get(key) or (key if key in _NAME_BY_CODE else None)
    return _NAME_BY_CODE.get(code) if code else None


def state_name(value) -> str | None:
    """'California', 'california' or 'CA' -> 'California'; anything else -> None."""
    return _STATE_BY_KEY.get(_key(value))


def continent(value) -> str | None:
    return _CONTINENT_BY_KEY.get(_key(value))


def is_other_region(value) -> bool:
    return bool(clean_text(value)) and continent(value) is None


# --- Lists sent to the API ----------------------------------------------------------

def normalise(regions, states, countries) -> tuple[dict, list[str]]:
    """
    Checks and tidies the three lists from a form or API call.
    Returns ({regions, states, countries}, errors).
      - regions: continents in their usual spelling; anything else is an Other
        region and is kept as typed. A bare "Other" (no name) is an error.
      - countries: names on the list become the list's spelling ("United
        States" -> "USA"); anything else is kept as typed (records from before
        v0.13.0 may hold such text).
      - states: must be US states or DC; dropped when the countries don't
        include the USA (the form hides State then).
    """
    errors = []
    lists = {"regions": regions, "states": states, "countries": countries}
    for name, value in lists.items():
        if value is None:
            lists[name] = []
        elif not isinstance(value, list) or not all(isinstance(v, str) for v in value):
            errors.append(f"'{name}' must be a list of names")
            lists[name] = []
        elif len(value) > MAX_ITEMS or any(len(v) > MAX_TEXT for v in value):
            errors.append(f"'{name}' is too long")
            lists[name] = []

    out_regions = []
    for v in unique(lists["regions"]):
        if _key(v) == "other":
            errors.append("Enter a name for the Other region")
            continue
        out_regions.append(continent(v) or v)

    out_countries = unique(country_name(v) or v for v in unique(lists["countries"]))

    out_states, bad = [], []
    for v in unique(lists["states"]):
        name = state_name(v)
        (out_states if name else bad).append(name or v)
    if bad:
        errors.append(f"Unknown state: {', '.join(bad)}")
    if USA not in out_countries:
        out_states = []

    return {"regions": unique(out_regions), "states": unique(out_states), "countries": out_countries}, errors


# --- Values from before v0.13.0 -------------------------------------------------------

def _one_region(text: str) -> tuple[list[str], list[str]] | None:
    """One legacy region text -> (regions, states), or None if it isn't a known value."""
    key = _key(text)
    if key in LEGACY_REGIONS:
        return list(LEGACY_REGIONS[key]), []
    state = state_name(text)
    if state:
        return ["North America"], [state]
    return None


def map_legacy_region(text) -> tuple[list[str], list[str]]:
    """
    A pre-v0.13.0 `region` text -> (regions, states):
      APJ, Asia -> Asia; EU, EMEA, Europe, UK -> Europe; North America;
      Latin America -> South America; Americas -> North and South America;
      a US state -> that state, with North America; anything else -> an
      Other region with the typed text. "California, New Mexico" maps each
      part when every part is known; otherwise the whole text is one Other.
    """
    text = clean_text(text)
    if not text:
        return [], []
    whole = _one_region(text)
    if whole:
        return whole
    parts = [p for p in _SPLIT.split(text) if p.strip()]
    mapped = [_one_region(p) for p in parts]
    if len(parts) > 1 and all(mapped):
        regions, states = [], []
        for r, s in mapped:
            regions += r
            states += s
        return unique(regions), unique(states)
    return [text], []


def map_legacy_country(text) -> tuple[list[str], list[str]]:
    """
    A pre-v0.13.0 free-text `country` -> (countries, unmatched).
    Each part ("USA, Canada", "France / Germany") becomes its list name;
    a part that isn't on the list is kept as typed and also returned in
    `unmatched`, so the migration's dry run can list it.
    """
    text = clean_text(text)
    if not text:
        return [], []
    whole = country_name(text)
    if whole:
        return [whole], []
    parts = [p for p in _SPLIT.split(text) if p.strip()] or [text]
    countries, unmatched = [], []
    for p in parts:
        name = country_name(p)
        countries.append(name or clean_text(p))
        if not name:
            unmatched.append(clean_text(p))
    if len(parts) > 1 and len(unmatched) == len(parts):  # "Middle East and North Africa": one text
        return [text], [text]
    return unique(countries), unmatched


def legacy_locations(reg: dict) -> dict:
    """
    {regions, states, countries, unmatchedCountries} for a record that still
    has `region` / `country` texts. A state found in the region also puts the
    USA in the countries, so the State field shows it.
    """
    regions, states = map_legacy_region(reg.get("region"))
    countries, unmatched = map_legacy_country(reg.get("country"))
    if states and USA not in countries:
        countries = [*countries, USA]
    return {"regions": regions, "states": states, "countries": countries, "unmatchedCountries": unmatched}


def _has_lists(reg: dict) -> bool:
    return any(isinstance(reg.get(k), list) for k in ("regions", "states", "countries"))


def regions_of(reg: dict) -> list[str]:
    return unique(reg.get("regions") or []) if _has_lists(reg) else legacy_locations(reg)["regions"]


def states_of(reg: dict) -> list[str]:
    return unique(reg.get("states") or []) if _has_lists(reg) else legacy_locations(reg)["states"]


def countries_of(reg: dict) -> list[str]:
    return unique(reg.get("countries") or []) if _has_lists(reg) else legacy_locations(reg)["countries"]


def locations_of(reg: dict) -> dict:
    if _has_lists(reg):
        return {"regions": regions_of(reg), "states": states_of(reg), "countries": countries_of(reg)}
    found = legacy_locations(reg)
    return {k: found[k] for k in ("regions", "states", "countries")}


GETTERS = {"regions": regions_of, "states": states_of, "countries": countries_of}


def from_request(data: dict) -> tuple[dict, list[str]]:
    """
    The location lists from an API payload. Takes `regions`, `states` and
    `countries`; a caller still sending the old single `region` / `country`
    texts (the v0.12 web app, for the few minutes between the backend and
    frontend deploys) gets them converted with the migration's mapping.
    The old keys are removed from `data`.
    """
    legacy_region = data.pop("region", None)
    legacy_country = data.pop("country", None)
    regions, states, countries = data.get("regions"), data.get("states"), data.get("countries")
    legacy_state = False
    if regions is None and states is None and legacy_region not in (None, ""):
        regions, states = map_legacy_region(legacy_region)
        legacy_state = bool(states)
    if countries is None and legacy_country not in (None, ""):
        countries = map_legacy_country(legacy_country)[0]
    if legacy_state and USA not in [country_name(c) or c for c in (countries or [])]:
        countries = [*(countries or []), USA]
    return normalise(regions, states, countries)


def joined(values, empty: str = "Not specified") -> str:
    return ", ".join(values) if values else empty
