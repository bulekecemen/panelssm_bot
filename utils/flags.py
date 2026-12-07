"""Emoji bendera negara untuk daftar nokos.

Provider nokos mengirim kode negara dalam bentuk slug Inggris (``indonesia``,
``unitedstates``, ``saudiarabia``). Modul ini memetakan slug/nama tersebut ke
kode ISO 3166-1 alpha-2, lalu membentuk emoji bendera dari kode itu sehingga
tidak ada emoji yang salah ketik.

Negara yang tidak dikenali memakai ``FALLBACK_FLAG``.
"""

from __future__ import annotations

import re

FALLBACK_FLAG = "🌐"

# slug (huruf kecil, tanpa spasi/tanda hubung) -> ISO 3166-1 alpha-2
ISO2 = {
    # Asia Tenggara
    "indonesia": "ID",
    "malaysia": "MY",
    "singapore": "SG",
    "thailand": "TH",
    "vietnam": "VN",
    "philippines": "PH",
    "brunei": "BN",
    "timorleste": "TL",
    # Asia Selatan & Timur
    "india": "IN",
    "pakistan": "PK",
    "bangladesh": "BD",
    "srilanka": "LK",
    "nepal": "NP",
    "bhutan": "BT",
    "maldives": "MV",
    "myanmar": "MM",
    "cambodia": "KH",
    "laos": "LA",
    "mongolia": "MN",
    "china": "CN",
    "hongkong": "HK",
    "macau": "MO",
    "macao": "MO",
    "taiwan": "TW",
    "japan": "JP",
    "southkorea": "KR",
    "korea": "KR",
    "northkorea": "KP",
    # Eropa Timur & Asia Tengah
    "russia": "RU",
    "ukraine": "UA",
    "belarus": "BY",
    "kazakhstan": "KZ",
    "uzbekistan": "UZ",
    "kyrgyzstan": "KG",
    "tajikistan": "TJ",
    "turkmenistan": "TM",
    "azerbaijan": "AZ",
    "armenia": "AM",
    "georgia": "GE",
    "moldova": "MD",
    # Eropa Tengah & Balkan
    "romania": "RO",
    "bulgaria": "BG",
    "serbia": "RS",
    "croatia": "HR",
    "slovenia": "SI",
    "slovakia": "SK",
    "czech": "CZ",
    "czechia": "CZ",
    "hungary": "HU",
    "poland": "PL",
    "lithuania": "LT",
    "latvia": "LV",
    "estonia": "EE",
    "albania": "AL",
    "bosnia": "BA",
    "bosniaandherzegovina": "BA",
    "macedonia": "MK",
    "northmacedonia": "MK",
    "montenegro": "ME",
    "kosovo": "XK",
    # Eropa Barat & Utara
    "finland": "FI",
    "sweden": "SE",
    "norway": "NO",
    "denmark": "DK",
    "germany": "DE",
    "netherlands": "NL",
    "holland": "NL",
    "belgium": "BE",
    "luxembourg": "LU",
    "france": "FR",
    "spain": "ES",
    "portugal": "PT",
    "italy": "IT",
    "greece": "GR",
    "cyprus": "CY",
    "malta": "MT",
    "ireland": "IE",
    "england": "GB",
    "unitedkingdom": "GB",
    "greatbritain": "GB",
    "uk": "GB",
    "scotland": "GB",
    "wales": "GB",
    "northernireland": "GB",
    "iceland": "IS",
    "switzerland": "CH",
    "austria": "AT",
    # Amerika
    "usa": "US",
    "unitedstates": "US",
    "unitedstatesofamerica": "US",
    "canada": "CA",
    "mexico": "MX",
    "brazil": "BR",
    "argentina": "AR",
    "chile": "CL",
    "colombia": "CO",
    "peru": "PE",
    "venezuela": "VE",
    "ecuador": "EC",
    "bolivia": "BO",
    "paraguay": "PY",
    "uruguay": "UY",
    "guatemala": "GT",
    "honduras": "HN",
    "elsalvador": "SV",
    "nicaragua": "NI",
    "costarica": "CR",
    "panama": "PA",
    "cuba": "CU",
    "dominicanrepublic": "DO",
    "haiti": "HT",
    "jamaica": "JM",
    "puertorico": "PR",
    "trinidadandtobago": "TT",
    "trinidad": "TT",
    "bahamas": "BS",
    "barbados": "BB",
    "guyana": "GY",
    "suriname": "SR",
    "belize": "BZ",
    # Afrika
    "egypt": "EG",
    "morocco": "MA",
    "algeria": "DZ",
    "tunisia": "TN",
    "libya": "LY",
    "sudan": "SD",
    "southsudan": "SS",
    "ethiopia": "ET",
    "eritrea": "ER",
    "djibouti": "DJ",
    "somalia": "SO",
    "kenya": "KE",
    "tanzania": "TZ",
    "uganda": "UG",
    "rwanda": "RW",
    "burundi": "BI",
    "nigeria": "NG",
    "ghana": "GH",
    "ivorycoast": "CI",
    "cotedivoire": "CI",
    "senegal": "SN",
    "mali": "ML",
    "burkinafaso": "BF",
    "niger": "NE",
    "chad": "TD",
    "cameroon": "CM",
    "gabon": "GA",
    "congo": "CG",
    "republicofthecongo": "CG",
    "drcongo": "CD",
    "democraticrepublicofthecongo": "CD",
    "angola": "AO",
    "zambia": "ZM",
    "zimbabwe": "ZW",
    "mozambique": "MZ",
    "madagascar": "MG",
    "mauritius": "MU",
    "seychelles": "SC",
    "botswana": "BW",
    "namibia": "NA",
    "southafrica": "ZA",
    "lesotho": "LS",
    "eswatini": "SZ",
    "swaziland": "SZ",
    "malawi": "MW",
    "guinea": "GN",
    "guineabissau": "GW",
    "sierraleone": "SL",
    "liberia": "LR",
    "togo": "TG",
    "benin": "BJ",
    "gambia": "GM",
    "mauritania": "MR",
    "capeverde": "CV",
    "saotomeandprincipe": "ST",
    "comoros": "KM",
    # Timur Tengah
    "saudiarabia": "SA",
    "uae": "AE",
    "unitedarabemirates": "AE",
    "qatar": "QA",
    "kuwait": "KW",
    "bahrain": "BH",
    "oman": "OM",
    "jordan": "JO",
    "lebanon": "LB",
    "syria": "SY",
    "iraq": "IQ",
    "iran": "IR",
    "israel": "IL",
    "palestine": "PS",
    "turkey": "TR",
    "turkiye": "TR",
    "yemen": "YE",
    "afghanistan": "AF",
    # Oseania
    "australia": "AU",
    "newzealand": "NZ",
    "fiji": "FJ",
    "papuanewguinea": "PG",
    "samoa": "WS",
    "tonga": "TO",
}

_SLUG_RE = re.compile(r"[^a-z]")


def _slug(value: str) -> str:
    return _SLUG_RE.sub("", str(value or "").lower())


def _emoji(code: str) -> str:
    """Bentuk emoji bendera dari kode ISO alpha-2 (mis. ``ID`` → 🇮🇩)."""

    return "".join(chr(0x1F1E6 + ord(char) - ord("A")) for char in code.upper())


VALID_ISO2 = set(ISO2.values()) | {"XK"}


def iso2_for(*values: str) -> "str | None":
    """Cari kode ISO dari kode negara provider dan/atau nama tampilannya."""

    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        # Nama/slug lebih dulu: "uk" berarti United Kingdom (bukan kode UK).
        code = ISO2.get(_slug(text))
        if code:
            return code
        upper = text.upper()
        if len(upper) == 2 and upper in VALID_ISO2:
            return upper
    return None


def flag_for(*values: str) -> str:
    """Emoji bendera untuk sebuah negara; 🌐 bila kode tidak dikenali."""

    code = iso2_for(*values)
    return _emoji(code) if code else FALLBACK_FLAG


def with_flag(label: str, *keys: str) -> str:
    """Awali label dengan bendera, tanpa menduplikasi bila sudah ada."""

    text = str(label or "").strip() or "-"
    flag = flag_for(*keys, text)
    return text if text.startswith(flag) else f"{flag} {text}"
