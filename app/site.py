"""Génère le site statique (dossier site/) publié gratuitement sur GitHub Pages."""
from __future__ import annotations

import json
import os
import shutil
import time
from dataclasses import asdict
from datetime import date
from pathlib import Path

from markupsafe import Markup
from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import analyzer, db, fiscal, telegram
from .sources import autoscout24 as as24

TPL_DIR = Path(__file__).parent / "templates"
REPO = os.getenv("GITHUB_REPOSITORY", "")


def _env() -> Environment:
    env = Environment(loader=FileSystemLoader(TPL_DIR), autoescape=select_autoescape(["html"]))
    env.filters["eur"] = telegram.eur
    env.filters["km"] = lambda v: f"{int(v or 0):,}".replace(",", " ")
    env.filters["ago"] = lambda ts: (time.strftime("%d/%m %H:%M UTC", time.gmtime(ts)) if ts else "jamais")
    env.filters["verdict"] = lambda a: analyzer.verdict(a["costs"]["profit"], a["costs"]["roi_pct"], a.get("confidence"))
    env.filters["src"] = lambda car: {"autoscout24.de": "AutoScout24", "kleinanzeigen.de": "Kleinanzeigen"}.get(
        car.get("source"), "mobile.de" if "mobile" in (car.get("source") or "") else car.get("source"))
    env.filters["tojson"] = lambda v: Markup(json.dumps(v, ensure_ascii=False).replace("</", "<\\/"))
    return env


def fiscal_data() -> dict:
    """Barèmes exportés pour le calculateur JavaScript (une seule source de vérité : fiscal.py)."""
    grids = {}
    for key, d in {"2015": date(2015, 6, 1), "2017": date(2017, 6, 1), "2018": date(2018, 6, 1),
                   "2019": date(2019, 6, 1), "2020a": date(2020, 1, 1), "2020b": date(2020, 6, 1),
                   "2021": date(2021, 6, 1), "2022": date(2022, 6, 1), "2023": date(2023, 6, 1),
                   "2024": date(2024, 6, 1), "2025": date(2025, 6, 1), "2026": date(2026, 6, 1)}.items():
        g = fiscal.co2_grid(d)
        grids[key] = {"label": g.label, "start": g.start_g, "values": g.values, "cap": g.cap}
    return {"grids": grids, "decote": fiscal.DECOTE, "caps": fiscal.CAP_TOTAL,
            "mass": {str(y): fiscal.mass_bands(date(y, 6, 1)) for y in range(2022, 2027)}}


def _src(car: dict) -> str:
    return {"autoscout24.de": "AutoScout24", "kleinanzeigen.de": "Kleinanzeigen"}.get(
        car.get("source"), "mobile.de" if "mobile" in (car.get("source") or "") else (car.get("source") or "?"))


def listing_json(r: dict) -> dict:
    """Résumé compact d'une annonce pour le tableau de bord (rendu côté navigateur)."""
    car, a = r["car"], r["analysis"]
    c, n = a["costs"], a.get("negotiation") or {}
    v = analyzer.verdict(c["profit"], c["roi_pct"], a.get("confidence"))
    hist = [h[1] for h in r.get("price_history") or [] if h and h[1]]
    return {
        "id": r["id"], "title": r["title"], "make": car.get("make") or "", "model": car.get("model") or "",
        "reg": (r.get("first_reg") or "")[:7], "year": int((r.get("first_reg") or "0")[:4] or 0),
        "km": r.get("km") or 0, "hp": car.get("hp"), "fuel": car.get("fuel_label") or "", "gear": car.get("transmission") or "",
        "img": (car.get("images") or [None])[0], "src": _src(car) + ({"NL": " 🇳🇱", "BE": " 🇧🇪", "AT": " 🇦🇹", "FR": " 🇫🇷"}.get(car.get("country"), "")), "url": car.get("url") or r.get("url"),
        "city": car.get("city") or "", "country": car.get("country") or "DE", "dist": c.get("distance_km"), "pro": car.get("seller_type") == "dealer",
        "seller": car.get("seller_name") or "", "phones": [p for p in car.get("seller_phones") or [] if p.get("number")],
        "wa": car.get("whatsapp"), "page": car.get("seller_page"),
        "price": r.get("price") or 0, "resale": c["resale_price"], "fees": round(c["total_cost"] - c["purchase_price"]),
        "profit": round(c["profit"]), "roi": c["roi_pct"], "nego": round(a.get("profit_after_nego") or 0),
        "target": n.get("target"), "opening": n.get("opening"), "conf": a.get("confidence") or 0, "score": a.get("score") or 0,
        "v": v, "first": r.get("first_seen"), "last": r.get("last_seen"),
        "drop": (hist[0] - hist[-1]) if len(hist) > 1 and hist[0] > hist[-1] else 0,
        "flags": (a.get("red_flags") or [])[:3],
        "fd": [[k, round(c.get(f) or 0)] for k, f in (("Transport", "transport"), ("Malus", "malus"), ("Carte grise", "carte_grise"),
               ("COC", "coc"), ("Contrôle technique", "ct"), ("Rapport historique", "vin_report"), ("Préparation", "prep"),
               ("Frais de revente", "resale_fees"), ("Imprévus", "contingency"), ("TVA à payer", "vat_to_pay")) if c.get(f)],
    }


def build(out: str = "site") -> int:
    outp = Path(out)
    if outp.exists():
        shutil.rmtree(outp)
    (outp / "deal").mkdir(parents=True)
    env = _env()
    s = db.get_settings()
    rows = [r for r in db.list_listings("score", 600)
            if not r.get("price") or s.min_purchase_eur <= r["price"] <= s.max_purchase_eur]
    common = {"settings": s, "last_scan": db.kv_get("last_scan"), "paused": db.kv_get("paused", False),
              "repo": REPO, "built": time.time()}
    stats = {"n": len(rows), "deals": sum(1 for r in rows if r["profit"] >= s.min_profit_eur),
             "best": max((r["profit"] for r in rows if (r["analysis"].get("confidence") or 0) >= 35), default=0)}

    def write(path: str, tpl: str, root: str, **ctx):
        (outp / path).write_text(env.get_template(tpl).render(root=root, page=path, **common, **ctx), encoding="utf-8")

    data = {"listings": [listing_json(r) for r in rows], "last_scan": db.kv_get("last_scan"),
            "paused": bool(db.kv_get("paused", False)),
            "mail": {"on": bool(os.getenv("MAIL_USER")), "error": db.kv_get("mobilede_mail_error"),
                     "last": db.kv_get("mobilede_mail_last")}, "built": time.time(),
            "min_profit": s.min_profit_eur, "min_roi": s.min_roi_pct}
    (outp / "data.js").write_text("window.IR=" + json.dumps(data, ensure_ascii=False).replace("</", "<\\/") + ";",
                                  encoding="utf-8")
    write("index.html", "index.html", "", stats=stats)
    write("annonces.html", "annonces.html", "")
    write("suivi.html", "suivi.html", "")
    for r in rows:
        write(f"deal/{r['id']}.html", "deal.html", "../", r=r, car=r["car"], a=r["analysis"],
              comps_url=as24.comparables_url(r["car"]) if r["car"].get("make") else None)
    write("searches.html", "searches.html", "", searches=db.q("SELECT * FROM searches ORDER BY id"))
    write("settings.html", "settings.html", "", s=asdict(s), cv=fiscal.cheval_price(date.today()))
    write("calc.html", "calc.html", "", fdata=fiscal_data(), sdict=asdict(s), today=date.today().isoformat())
    (outp / ".nojekyll").write_text("")
    (outp / "robots.txt").write_text("User-agent: *\nDisallow: /\n")
    return len(rows)
