"""AutoScout24 : annonces Allemagne (.de) + comparables France (.fr) pour estimer la revente."""
from __future__ import annotations

import re
import statistics
from datetime import date, datetime
from urllib.parse import urlencode, urlparse, parse_qsl, urlunparse

from .. import fetch

DE = "https://www.autoscout24.de"
FR = "https://www.autoscout24.fr"

FUEL_MAP = {"b": "petrol", "d": "diesel", "e": "electric", "2": "hybrid_petrol", "3": "hybrid_diesel",
            "l": "lpg", "c": "cng", "h": "hydrogen", "m": "ethanol", "o": "other"}


def _num(s) -> float | None:
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    digits = re.sub(r"[^\d,\.]", "", str(s)).replace(".", "").replace(",", ".")
    try:
        return float(digits) if digits else None
    except ValueError:
        return None


def _reg_date(s: str | None) -> date | None:
    """'07-2022', '07/2022' ou '2022-07-01'."""
    if not s:
        return None
    m = re.match(r"(\d{4})-(\d{2})", s)
    if m:
        return date(int(m.group(1)), int(m.group(2)), 1)
    m = re.match(r"(\d{1,2})[-/](\d{4})", s)
    if m:
        return date(int(m.group(2)), int(m.group(1)), 1)
    return None


def with_params(url: str, **params) -> str:
    u = urlparse(url)
    q = dict(parse_qsl(u.query))
    q.update({k: str(v) for k, v in params.items() if v is not None})
    return urlunparse(u._replace(query=urlencode(q)))


def newest_url(search_url: str) -> str:
    """Force le tri 'plus récentes d'abord' sur une URL de recherche AutoScout24."""
    return with_params(search_url, sort="age", desc=1)


# ---------------------------------------------------------------- recherche
def parse_search(nd: dict) -> list[dict]:
    pp = nd["props"]["pageProps"]
    out = []
    for l in pp.get("listings", []):
        t = l.get("tracking", {})
        out.append({
            "id": l["id"],
            "url": (DE + l["url"]) if l["url"].startswith("/") else l["url"],
            "price": _num(t.get("price")) or (l.get("price") or {}).get("priceRaw"),
            "km": _num(t.get("mileage")),
            "first_reg": t.get("firstRegistration"),
            "make": l["vehicle"].get("make"), "model": l["vehicle"].get("model"),
            "image": (l.get("images") or [None])[0],
            "price_label": t.get("priceLabel"),
        })
    return out


def search(search_url: str, pages: int = 1) -> list[dict]:
    out: list[dict] = []
    for p in range(1, pages + 1):
        nd = fetch.get_next_data(with_params(newest_url(search_url), page=p) if p > 1 else newest_url(search_url))
        if not nd:
            break
        out += parse_search(nd)
    return out


# ---------------------------------------------------------------- fiche détaillée
def parse_detail(nd: dict, url: str = "") -> dict:
    ld = nd["props"]["pageProps"]["listingDetails"]
    v = ld["vehicle"]
    prices = ld.get("prices") or {}
    pub = prices.get("public") or prices.get("dealer") or {}
    seller = ld.get("seller") or {}
    loc = ld.get("location") or {}
    fuel_code = ((v.get("fuelCategory") or {}).get("raw") or "").lower()
    fuel = FUEL_MAP.get(fuel_code, "other")
    co2 = (v.get("co2emissionInGramPerKmWithFallback") or {}).get("raw")
    wltp = v.get("wltp") or {}
    if isinstance(wltp, dict):
        co2 = co2 or _num((wltp.get("co2Emission") or wltp.get("co2emission") or {}).get("raw")
                          if isinstance(wltp.get("co2Emission") or wltp.get("co2emission"), dict) else None)
    imgs = ld.get("images") or []
    images = [i if isinstance(i, str) else (i.get("url") or i.get("href")) for i in imgs][:12]
    images = [re.sub(r"/\d+x\d+\.(webp|jpg)$", "/720x540.jpg", i) for i in images if i]
    hu = v.get("nextVehicleSafetyInspection")
    return {
        "source": "autoscout24.de",
        "id": ld["id"],
        "url": url or f"{DE}/angebote/{ld['id']}",
        "title": f"{v.get('make', '')} {v.get('model', '')} {v.get('modelVersionInput') or ''}".strip(),
        "make": v.get("make"), "model": v.get("model"), "model_group": v.get("modelGroup"),
        "make_id": v.get("makeId"), "model_id": v.get("modelId") or v.get("modelOrModelLineId"),
        "version": v.get("modelVersionInput"),
        "body": v.get("bodyType"), "color": v.get("bodyColor"),
        "first_reg": (v.get("firstRegistrationDateRaw") or "")[:10],
        "km": v.get("mileageInKmRaw") or _num(v.get("mileageInKm")),
        "kw": v.get("rawPowerInKw"), "hp": v.get("rawPowerInHp"),
        "fuel": fuel, "fuel_code": fuel_code, "fuel_label": (v.get("fuelCategory") or {}).get("formatted"),
        "transmission": v.get("transmissionType"),
        "co2": _num(co2), "mass_kg": _num(v.get("weight")),
        "euro_norm": (v.get("environmentEuDirective") or {}).get("formatted"),
        "owners": v.get("noOfPreviousOwners"), "had_accident": v.get("hadAccident"),
        "damage": v.get("damageConditions") or [], "full_service": v.get("hasFullServiceHistory"),
        "non_smoking": v.get("nonSmoking"), "hu_until": hu,
        "price": pub.get("priceRaw"), "price_net": pub.get("netPriceRaw"),
        "vat_deductible": bool(pub.get("taxDeductible")), "vat_rate": pub.get("vatRate"),
        "negotiable": pub.get("negotiable"),
        "market_median_de": pub.get("median"), "price_category": pub.get("category"),
        "eval_ranges": pub.get("evaluationRanges") or [],
        "seller_type": "dealer" if seller.get("isDealer") else "private",
        "seller_name": seller.get("companyName") or seller.get("contactName"),
        "seller_phone": next((p.get("callTo") for p in seller.get("phones") or [] if p.get("callTo")), None),
        "seller_phones": [{"type": p.get("phoneType"), "label": p.get("formattedNumber"),
                           "number": re.sub(r"[^\d+]", "", p.get("callTo") or (p.get("formattedNumber") or "").replace("(0)", ""))}
                          for p in seller.get("phones") or []],
        "seller_page": (seller.get("links") or {}).get("infoPage"),
        "whatsapp": re.sub(r"[^\d]", "", str(ld.get("whatsappNumber") or "").replace("(0)", "")) or None,
        "country": loc.get("countryCode") or "DE", "city": loc.get("city"), "zip": loc.get("zip"), "lat": loc.get("latitude"), "lon": loc.get("longitude"),
        "description": re.sub(r"<[^>]+>", " ", ld.get("description") or ""),
        "created": ld.get("createdTimestampWithOffset"),
        "status": ld.get("status"),
        "images": images,
        "warranty": ld.get("warranty"),
    }


def detail(url: str) -> dict | None:
    nd = fetch.get_next_data(url)
    if not nd or "listingDetails" not in nd.get("props", {}).get("pageProps", {}):
        return None
    return parse_detail(nd, url)


# ---------------------------------------------------------------- comparables France
def comparables_url(car: dict, page: int = 1) -> str:
    reg = _reg_date(car["first_reg"]) or date.today()
    km = car.get("km") or 0
    kw = car.get("kw") or 0
    params = {
        "atype": "C", "cy": "F", "ustate": "N,U", "sort": "standard", "desc": 0,
        "fregfrom": reg.year - 1, "fregto": reg.year + 1,
        "kmfrom": int(max(0, km * 0.6 - 5000)), "kmto": int(km * 1.4 + 10000),
        "page": page,
    }
    if car.get("fuel_code"):
        params["fuel"] = car["fuel_code"].upper()
    if kw:
        params.update(powertype="kw", powerfrom=int(kw * 0.9), powerto=int(kw * 1.1) + 1)
    if car.get("make_id") and car.get("model_id"):
        params["mmmv"] = f"{car['make_id']}|{car['model_id']}||"
        return f"{FR}/lst?{urlencode(params)}"
    # Annonce d'un autre site : on passe par les noms (slugs AutoScout24), ex. /lst/bmw/3er
    make = slug(car.get("make") or "")
    model = slug(car.get("model_group") or car.get("model") or "")
    return f"{FR}/lst/{make}/{model}?{urlencode(params)}"


BODY = {"break": ("kombi", "touring", "avant", "variant", "break", "estate", "sw", "sports tourer", "t-modell", "station", "combi", "sportbrake", "shooting"),
        "berline": ("limousine", "berline", "sedan", "lim"),
        "cabrio": ("cabrio", "cabriolet", "roadster"), "coupe": ("coupé", "coupe"),
        "suv": ("suv", "geländewagen", "pick-up", "4x4", "crossover"),
        "compacte": ("kleinwagen", "citadine", "compacte", "hatchback", "sportback", "schrägheck")}


def body_class(s) -> str | None:
    s = (s or "").lower()
    for k, words in BODY.items():
        if any(w in s for w in words):
            return k
    return None


def gearbox_auto(s) -> bool | None:
    s = (s or "").lower()
    if not s:
        return None
    return any(w in s for w in ("auto", "dsg", "tronic", "cvt", "dct"))


def slug(s: str) -> str:
    s = s.lower().strip().replace("_", "-").replace(" ", "-")
    return {"vw": "volkswagen", "mercedes": "mercedes-benz"}.get(s, s)


def parse_comparables(nd: dict) -> list[dict]:
    pp = nd["props"]["pageProps"]
    out = []
    for l in pp.get("listings", []):
        t = l.get("tracking", {})
        p, km, reg = _num(t.get("price")), _num(t.get("mileage")), _reg_date(t.get("firstRegistration"))
        if p and km is not None and reg and (l.get("location") or {}).get("countryCode", "FR") == "FR":
            v = l.get("vehicle") or {}
            out.append({"price": p, "km": km, "reg": reg.isoformat(), "url": FR + l["url"],
                        "private": (l.get("seller") or {}).get("type") != "Dealer",
                        "body": body_class(v.get("variant")), "auto": gearbox_auto(v.get("transmission")),
                        "title": f"{l['vehicle'].get('make')} {l['vehicle'].get('model')} "
                                 f"{l['vehicle'].get('modelVersionInput') or ''}".strip()})
    return out


def fetch_comparables(car: dict, pages: int = 2) -> list[dict]:
    comps: list[dict] = []
    for p in range(1, pages + 1):
        nd = fetch.get_next_data(comparables_url(car, p))
        if not nd:
            break
        batch = parse_comparables(nd)
        comps += batch
        if len(batch) < 20:
            break
    return comps


DEALER_PREMIUM = 0.08  # écart constaté prix garage (avec garantie) / prix particulier


def estimate_resale(car: dict, comps: list[dict], on: date | None = None) -> dict:
    """Prix FR affiché estimé pour CE véhicule : régression prix ~ km + âge si assez de points, sinon médiane ajustée."""
    on = on or date.today()
    reg = _reg_date(car["first_reg"]) or on
    age_t = (on - reg).days / 30.4
    km_t = car.get("km") or 0
    # même carrosserie (break ≠ berline) et même boîte, si assez d'annonces pour rester fiable
    body, auto = body_class(car.get("body")), gearbox_auto(car.get("transmission"))
    same = [c for c in comps if (not body or not c.get("body") or c["body"] == body)
            and (auto is None or c.get("auto") is None or c["auto"] == auto)]
    if len(same) >= 6:
        comps = same
    # Prix « particulier » : on revend en particulier, sans garantie garage -> annonces de pros ramenées à -8 %
    n_priv = sum(1 for c in comps if c.get("private"))
    pts = [(c["price"] * (1 if c.get("private", True) else 1 - DEALER_PREMIUM), c["km"],
            (on - date.fromisoformat(c["reg"])).days / 30.4) for c in comps]
    n = len(pts)
    if n == 0:
        return {"estimate": None, "n": 0, "confidence": 0, "method": "aucun comparable"}
    prices = [p for p, _, _ in pts]
    med = statistics.median(prices)
    est = None
    method = "médiane ajustée km"
    if n >= 10:
        try:
            est = _ols_predict(pts, km_t, age_t)
            method = f"régression sur {n} annonces FR"
        except (ValueError, ZeroDivisionError):
            est = None
    if est is None or not (0.6 * med <= est <= 1.4 * med):
        med_km = statistics.median(k for _, k, _ in pts)
        est = med - 0.06 * (km_t - med_km)
        method = f"médiane de {n} annonces FR ajustée au km"
    # les 5 annonces FR les plus proches (âge + km) : preuves cliquables du prix de revente
    near = sorted(comps, key=lambda c: abs((on - date.fromisoformat(c["reg"])).days / 30.4 - age_t) / 12
                  + abs(c["km"] - km_t) / 20000)[:5]
    closest = [{"url": c["url"], "price": c["price"], "km": c["km"], "year": c["reg"][:4], "title": c.get("title", "")[:70],
                "private": bool(c.get("private"))} for c in near]
    spread = (statistics.pstdev(prices) / med) if n > 1 else 0.5
    conf = min(100, int(20 + 6 * min(n, 10) - 60 * min(spread, 0.5)))
    return {"estimate": round(est, -1), "n": n, "n_private": n_priv, "median": med, "confidence": max(conf, 5),
            "method": method + (f" · prix pros −{int(DEALER_PREMIUM * 100)} % (garantie garage)" if n_priv < n else ""),
            "low": round(min(prices)), "high": round(max(prices)), "closest": closest}


def _ols_predict(pts, km_t, age_t) -> float:
    # price = a + b*km + c*age  (moindres carrés, 3 variables, résolution par Cramer)
    n = len(pts)
    sx = sum(k for _, k, _ in pts); sy = sum(a for _, _, a in pts); sp = sum(p for p, _, _ in pts)
    sxx = sum(k * k for _, k, _ in pts); syy = sum(a * a for _, _, a in pts); sxy = sum(k * a for _, k, a in pts)
    sxp = sum(k * p for p, k, _ in pts); syp = sum(a * p for p, _, a in pts)
    m = [[n, sx, sy], [sx, sxx, sxy], [sy, sxy, syy]]
    r = [sp, sxp, syp]

    def det(a):
        return (a[0][0] * (a[1][1] * a[2][2] - a[1][2] * a[2][1]) - a[0][1] * (a[1][0] * a[2][2] - a[1][2] * a[2][0])
                + a[0][2] * (a[1][0] * a[2][1] - a[1][1] * a[2][0]))
    d = det(m)
    if abs(d) < 1e-9:
        raise ValueError("singulier")
    coef = []
    for i in range(3):
        mi = [row[:] for row in m]
        for j in range(3):
            mi[j][i] = r[j]
        coef.append(det(mi) / d)
    a, b, c = coef
    if b > 0 or c > 50:  # incohérent (prix qui monte avec le km/âge) -> rejeté
        raise ValueError("pente incohérente")
    return a + b * km_t + c * age_t


def days_online(car: dict, now: datetime | None = None) -> int | None:
    if not car.get("created"):
        return None
    try:
        created = datetime.fromisoformat(car["created"].replace("Z", "+00:00"))
    except ValueError:
        return None
    now = now or datetime.now(created.tzinfo)
    return max(0, (now - created).days)
