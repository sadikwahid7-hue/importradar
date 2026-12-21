"""Kleinanzeigen.de (le « Leboncoin allemand ») : surtout des particuliers, prix souvent négociables (VB)."""
from __future__ import annotations

import html as htmlmod
import json
import re
from datetime import date

from .. import fetch

BASE = "https://www.kleinanzeigen.de"
FUEL = {"benzin": ("petrol", "b"), "diesel": ("diesel", "d"), "elektro": ("electric", "e"),
        "hybrid": ("hybrid_petrol", "2"), "autogas": ("lpg", "l"), "lpg": ("lpg", "l"), "erdgas": ("cng", "c")}


def _int(s) -> int | None:
    d = re.sub(r"[^\d]", "", str(s or ""))
    return int(d) if d else None


def _text(fragment: str) -> str:
    t = re.sub(r"<script.*?</script>|<svg.*?</svg>|<style.*?</style>", " ", fragment, flags=re.S)
    return htmlmod.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " | ", t)))


def parse_search(page: str) -> list[dict]:
    out = []
    for part in page.split("<article ")[1:]:
        art = part.split("</article>")[0]
        m = re.search(r'data-adid="(\d+)"', art)
        href = re.search(r'data-href="([^"]+)"', art)
        if not (m and href):
            continue
        txt = _text(art)
        price = re.search(r"([\d\.]+) € ?(VB)?", txt)
        km = re.search(r"([\d\.]+) km", txt)
        ez = re.search(r"EZ (\d{2})/(\d{4})", txt)
        img = re.search(r'src="(https://img\.kleinanzeigen\.de[^"]+)"', art)
        out.append({
            "id": f"ka-{m.group(1)}", "url": BASE + href.group(1),
            "price": _int(price.group(1)) if price else None,
            "km": _int(km.group(1)) if km else None,
            "first_reg": f"{ez.group(1)}-{ez.group(2)}" if ez else None,
            "image": img.group(1) if img else None,
        })
    return out


def search(url: str) -> list[dict]:
    page = fetch.get_html(url, marker="data-adid")
    return parse_search(page) if page else []


def _tracking(page: str) -> dict:
    i = page.find('"Erstzulassungsjahr"')
    if i < 0:
        return {}
    s = page.rfind("{", 0, i)
    depth = 0
    for j in range(s, len(page)):
        if page[j] == "{":
            depth += 1
        elif page[j] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(page[s:j + 1])
                except json.JSONDecodeError:
                    return {}
    return {}


def _meta(page: str, prop: str) -> str | None:
    m = re.search(rf'<meta property="{prop}" content="([^"]*)"', page)
    return htmlmod.unescape(m.group(1)) if m else None


def parse_detail(page: str, url: str) -> dict | None:
    t = _tracking(page)
    if not t:
        return None
    adid = t.get("adid") or re.search(r"/(\d+)-\d+-\d+", url).group(1)
    year, month = _int(t.get("Erstzulassungsjahr")), _int(t.get("Erstzulassungsmonat")) or 1
    ps = _int(t.get("Leistung"))
    fuel, fuel_code = FUEL.get((t.get("Kraftstoffart") or "").lower(), ("other", ""))
    desc_m = re.search(r'id="viewad-description-text"[^>]*>(.*?)</p>', page, re.S)
    desc = _text(desc_m.group(1)) if desc_m else ""
    # bloc "Details" du JSON-LD : HU, nombre de propriétaires, cylindrée…
    details = " ".join(re.findall(r'"description":"((?:[^"\\]|\\.)*Anzahl der Fahrzeughalter(?:[^"\\]|\\.)*)"', page))
    details = details.replace("\\n", "\n")
    hu = re.search(r"HU: (\d{2}/\d{4}|Neu)", details)
    owners = re.search(r"Anzahl der Fahrzeughalter: (\d+)", details)
    price_m = re.search(r'id="viewad-price"[^>]*>(.*?)</', page, re.S)
    price_txt = _text(price_m.group(1)) if price_m else ""
    loc = re.search(r'id="viewad-locality"[^>]*>(.*?)</', page, re.S)
    images = list(dict.fromkeys(re.findall(r'(https://img\.kleinanzeigen\.de/api/v1/prod-ads/images/[^"?]+)\?rule=\$_59', page)))
    title = _meta(page, "og:title") or ""
    make = (t.get("Marke") or "").replace("_", "-")
    lat, lon = _meta(page, "og:latitude"), _meta(page, "og:longitude")
    created = re.search(r'id="viewad-extra-info".*?<span>(\d{2})\.(\d{2})\.(\d{4})</span>', page, re.S)
    return {
        "source": "kleinanzeigen.de", "id": f"ka-{adid}", "url": url, "title": title,
        "make": make.upper() if len(make) <= 3 else make.title(), "model": t.get("Modell"),
        "model_group": t.get("Modell"), "make_id": None, "model_id": None, "version": None,
        "body": t.get("Fahrzeugtyp"), "color": t.get("Aussenfarbe"),
        "first_reg": date(year, min(max(month, 1), 12), 1).isoformat() if year else "",
        "km": _int(t.get("Kilometerstand")), "kw": round(ps * 0.7355) if ps else None, "hp": ps,
        "fuel": fuel, "fuel_code": fuel_code, "fuel_label": (t.get("Kraftstoffart") or "").title(),
        "transmission": (t.get("Getriebe") or "").title(), "co2": None, "mass_kg": None, "euro_norm": None,
        "owners": _int(owners.group(1)) if owners else None,
        "had_accident": t.get("Fahrzeugzustand") not in (None, "", "nein", "unbeschaedigt"),
        "damage": [], "full_service": None, "non_smoking": None,
        "hu_until": (date.today().strftime("%m/") + str(date.today().year + 2)) if hu and hu.group(1) == "Neu"
        else (hu.group(1) if hu else None),
        "price": _int(t.get("ExactPreis")) or _int(price_txt), "price_net": None, "vat_deductible": False,
        "vat_rate": None, "negotiable": "VB" in price_txt, "market_median_de": None, "price_category": None,
        "eval_ranges": [], "seller_type": "dealer" if t.get("Verkaeufer") == "gewerblich" else "private",
        "seller_name": None, "seller_phone": None,
        "city": _text(loc.group(1)).strip(" |") if loc else t.get("city"), "zip": t.get("plz"),
        "lat": float(lat) if lat else None, "lon": float(lon) if lon else None,
        "description": desc,
        "created": f"{created.group(3)}-{created.group(2)}-{created.group(1)}T00:00:00+00:00" if created else None,
        "status": "Active", "images": [i + "?rule=$_59.JPG" for i in images[:12]], "warranty": None,
    }


def detail(url: str) -> dict | None:
    page = fetch.get_html(url, marker="Erstzulassungsjahr")
    return parse_detail(page, url) if page else None
