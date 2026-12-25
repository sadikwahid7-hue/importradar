"""Résultats de l'étude de marché (config/market.json, produite par tools/market_study.py).

Un modèle « qui se revend bien » = une case modèle × tranche d'années où, pour une voiture typique,
le prix français (équivalent particulier) dépasse le prix allemand + tous les frais, sur un marché
français assez profond pour revendre vite.
"""
from __future__ import annotations

import json
import os
import re
from functools import lru_cache

from .sources.autoscout24 import slug

MIN_FR_LISTINGS = 30   # assez d'annonces en France pour que la revente soit rapide
MIN_PROFIT = 300       # bénéfice typique minimum pour classer la case « gagnante »


@lru_cache(maxsize=1)
def _load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"cells": []}


def data() -> dict:
    return _load(os.path.join(os.getenv("CONFIG_DIR", "config"), "market.json"))


def is_winner(c: dict) -> bool:
    return c["profit"] >= MIN_PROFIT and c["n_fr"] >= MIN_FR_LISTINGS


def winners() -> list[dict]:
    return sorted((c for c in data().get("cells", []) if is_winner(c)), key=lambda c: -(c["profit"] + 1500 * c.get("demand", 0)))


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", slug(s or "").replace("klasse", "").replace("classe", ""))


def cell_for(car: dict) -> dict | None:
    """Case de l'étude qui correspond à cette voiture (même marque, même modèle, même tranche d'années)."""
    try:
        year = int(str(car.get("first_reg") or "")[:4])
    except ValueError:
        return None
    make = _norm(car.get("make"))
    names = {_norm(car.get("model_group")), _norm(car.get("model"))} - {""}
    for c in data().get("cells", []):
        if _norm(c["make"]) == make and c["y0"] <= year <= c["y1"] and _norm(c["model"]) in names:
            return c
    return None


def hot_label(car: dict) -> str | None:
    c = cell_for(car)
    if not c or not is_winner(c):
        return None
    return f"{c['n_fr']} en vente en France, ~{int(c['profit'])} € de bénéfice typique ({c['years']})"


def hunt_searches(min_price: float, max_price: float, limit: int = 12) -> list[dict]:
    """Recherches AutoScout24 DE (garages, plus récentes d'abord) pour les modèles gagnants de l'étude,
    dans le budget d'achat : prix plafonné juste au-dessus du prix allemand typique (on cherche les petits prix)."""
    out = []
    for c in winners():
        lo, hi = max(min_price, 0), min(max_price, round(c["de_price"] * 1.05, -2))
        if hi <= lo:
            continue  # modèle gagnant mais hors budget
        q = (f"atype=C&cy=D&ustate=N%2CU&custtype=D&sort=age&desc=1&fregfrom={c['y0']}&fregto={c['y1']}"
             f"&kmto=180000&pricefrom={int(lo)}&priceto={int(hi)}")
        out.append({"name": f"🔥 Gagnant FR · {c['make']} {c['model']} {c['years']} · ≤ {int(hi)} €",
                    "url": f"https://www.autoscout24.de/lst/{slug(c['make'])}/{c['model']}?{q}", "active": True})
        if len(out) >= limit:
            break
    return out
