"""Étude de marché : quels modèles se revendent bien en France et s'achètent moins cher en Allemagne ?

Pour chaque modèle courant et chaque tranche d'années, on lit sur AutoScout24 :
- en France : nombre d'annonces (profondeur du marché), prix et km médians, part d'annonces très demandées ;
- en Allemagne (garages uniquement) : nombre d'annonces, prix, km, puissance et CO2 médians.
Puis on calcule le bénéfice net d'une voiture « typique » avec le même moteur de frais que le bot
(transport, carte grise, malus, CT, plaques, assurance, revente −6 %…). Résultat : config/market.json.

Lancé par .github/workflows/market.yml (manuellement et chaque lundi). Durée : ~30 min.
"""
from __future__ import annotations

import json
import logging
import random
import re
import statistics
import sys
import time
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import costs, fetch  # noqa: E402
from app.sources import autoscout24 as as24  # noqa: E402

log = logging.getLogger("market")

# Modèles les plus vendus d'occasion en France (classements AAA Data / L'argus) + valeurs sûres importables
MODELS = [
    ("Renault", "clio"), ("Renault", "captur"), ("Renault", "megane"), ("Renault", "twingo"), ("Renault", "kadjar"),
    ("Dacia", "sandero"), ("Dacia", "duster"),
    ("Peugeot", "208"), ("Peugeot", "308"), ("Peugeot", "2008"), ("Peugeot", "3008"), ("Peugeot", "5008"),
    ("Citroen", "c3"), ("Citroen", "c4"), ("Citroen", "c3-aircross"),
    ("Volkswagen", "golf"), ("Volkswagen", "polo"), ("Volkswagen", "tiguan"), ("Volkswagen", "t-roc"), ("Volkswagen", "up!"),
    ("Audi", "a1"), ("Audi", "a3"), ("Audi", "q3"), ("BMW", "1er"), ("BMW", "3er"), ("BMW", "x1"),
    ("Mercedes-Benz", "a-klasse"), ("Mercedes-Benz", "c-klasse"),
    ("Ford", "fiesta"), ("Ford", "focus"), ("Ford", "kuga"), ("Toyota", "yaris"), ("Toyota", "c-hr"), ("Toyota", "auris"),
    ("Opel", "corsa"), ("Opel", "astra"), ("Fiat", "500"), ("Fiat", "panda"), ("Seat", "ibiza"), ("Seat", "leon"),
    ("Skoda", "octavia"), ("Skoda", "fabia"), ("Nissan", "qashqai"), ("Nissan", "juke"), ("Hyundai", "tucson"),
    ("Kia", "sportage"), ("MINI", "cooper"),
]
BANDS = [(2006, 2010), (2011, 2014), (2015, 2018), (2019, 2022)]
FUEL = {"diesel": "diesel", "essence": "petrol", "benzin": "petrol", "électrique": "electric", "elektro": "electric"}


def _detail(l: dict, icon: str) -> str:
    return next((d.get("data") or "" for d in l.get("vehicleDetails") or [] if d.get("iconName") == icon), "")


def _rows(nd: dict, country: str) -> tuple[int, list[dict]]:
    pp = nd["props"]["pageProps"]
    out = []
    for l in pp.get("listings", []):
        t = l.get("tracking", {})
        p, km = as24._num(t.get("price")), as24._num(t.get("mileage"))
        if not (p and km is not None) or (l.get("location") or {}).get("countryCode", country) != country:
            continue
        kw = re.search(r"(\d{2,3})\s?kW", _detail(l, "speedometer"))
        co2 = next((re.search(r"(\d{2,3})\s?g", str(w)) for w in l.get("wltpValues") or [] if "g" in str(w)), None)
        fuel = (l.get("vehicle") or {}).get("fuel") or ""
        out.append({"price": p, "km": km, "kw": int(kw.group(1)) if kw else None, "co2": int(co2.group(1)) if co2 else None,
                    "private": (l.get("seller") or {}).get("type") != "Dealer", "fuel": fuel.lower(),
                    "leads": (l.get("statistics") or {}).get("leadsRange"), "url": (as24.FR if country == "FR" else as24.DE) + l["url"]})
    return int(pp.get("numberOfResults") or 0), out


def fetch_cell(make: str, model: str, y0: int, y1: int, country: str, pages: int = 2) -> tuple[int, list[dict], str]:
    base = as24.FR if country == "FR" else as24.DE
    params = {"atype": "C", "cy": "F" if country == "FR" else "D", "ustate": "N,U", "sort": "standard", "desc": 0,
              "fregfrom": y0, "fregto": y1, "kmfrom": 20000, "kmto": 180000}
    if country == "DE":
        params["custtype"] = "D"  # on n'achète qu'à des garages
    url = f"{base}/lst/{as24.slug(make)}/{model}?{urlencode(params)}"
    total, rows = 0, []
    for p in range(1, pages + 1):
        nd = fetch.get_next_data(url + f"&page={p}")
        time.sleep(random.uniform(0.8, 1.8))
        if not nd:
            break
        n, batch = _rows(nd, country)
        total = total or n
        rows += batch
        if len(batch) < 19:
            break
    return total, rows, url


def med(xs):
    xs = [x for x in xs if x is not None]
    return statistics.median(xs) if xs else None


def analyse(make, model, y0, y1, fr, de, s: costs.Settings) -> dict | None:
    (n_fr, rf, url_fr), (n_de, rd, url_de) = fr, de
    if len(rf) < 6 or len(rd) < 6:
        return None
    fr_price = med([r["price"] * (1 if r["private"] else 1 - as24.DEALER_PREMIUM) for r in rf])  # équivalent particulier
    fr_km, de_price, de_km = med([r["km"] for r in rf]), med([r["price"] for r in rd]), med([r["km"] for r in rd])
    fr_adj = fr_price - 0.05 * (de_km - fr_km)  # ramène le prix FR au kilométrage allemand typique
    fuels = [FUEL.get(r["fuel"].split("/")[0].strip(), "petrol") for r in rd]
    fuel = max(set(fuels), key=fuels.count)
    kw, co2 = med([r["kw"] for r in rd]) or 70, med([r["co2"] for r in rd])
    mid = (y0 + y1) // 2
    cb = costs.compute(price_gross=de_price, price_net=None, vat_deductible=False, first_reg=date(mid, 6, 1), km=int(de_km),
                       co2=co2, kw=kw, mass_kg=None, fuel=fuel, hybrid=None, seller_is_dealer=True, lat=None, lon=None,
                       resale_listed=fr_adj, s=s, distance_km=650)
    # intérêt des acheteurs FR : AutoScout24 classe chaque annonce par nombre de contacts reçus
    lv = {"Zero": 0, "None": 0, "Few": 1, "Some": 2, "Many": 3, "Lots": 3}
    known = [lv[r["leads"]] for r in rf if r["leads"] in lv]
    hot = (sum(known) / (3 * len(known))) if known else 0
    return {"make": make, "model": model, "years": f"{y0}-{y1}", "y0": y0, "y1": y1,
            "n_fr": n_fr, "n_de": n_de, "fr_price": round(fr_adj, -1), "de_price": round(de_price, -1),
            "fr_km": round(fr_km, -3), "de_km": round(de_km, -3), "gap": round(fr_adj - de_price, -1),
            "fees": round(cb.total_cost - cb.purchase_price), "profit": round(cb.profit), "roi": cb.roi_pct,
            "malus": round(cb.malus), "co2_known": co2 is not None, "demand": round(hot, 2),
            "url_fr": url_fr, "url_de": url_de, "ex_fr": [r["url"] for r in sorted(rf, key=lambda r: abs(r["km"] - de_km))[:3]]}


def main(out_path: str = "config/market.json") -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    s = costs.Settings()
    cells = []
    for make, model in MODELS:
        for y0, y1 in BANDS:
            try:
                fr = fetch_cell(make, model, y0, y1, "FR")
                de = fetch_cell(make, model, y0, y1, "DE")
                r = analyse(make, model, y0, y1, fr, de, s)
            except Exception:  # noqa: BLE001
                log.exception("%s %s %s-%s", make, model, y0, y1)
                continue
            log.info("%s %s %s-%s : FR %s annonces, DE %s → %s", make, model, y0, y1, fr[0], de[0],
                     f"bénéfice {r['profit']} €" if r else "pas assez de données")
            if r:
                cells.append(r)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps({"generated": time.time(), "cells": cells}, ensure_ascii=False, indent=1))
    log.info("étude terminée : %s cases", len(cells))


if __name__ == "__main__":
    main(*sys.argv[1:])
