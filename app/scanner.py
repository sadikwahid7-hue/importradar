"""Boucle de surveillance : nouvelles annonces -> fiche -> comparables FR -> calcul -> alerte."""
from __future__ import annotations

import logging
import os
import json
import random
import threading
import time

from . import analyzer, db, market, telegram
from .sources import autoscout24 as as24, kleinanzeigen as ka


def source_for(url: str):
    return ka if "kleinanzeigen.de" in url else as24

log = logging.getLogger("scanner")
INTERVAL_MIN = float(os.getenv("SCAN_INTERVAL_MIN", "10"))
MAX_DETAILS_PER_SEARCH = int(os.getenv("MAX_DETAILS_PER_SEARCH", "12"))


def comps_for(car: dict) -> list[dict]:
    key = "v2|" + as24.comparables_url(car)  # v2 : comparables avec type de vendeur, carrosserie, boîte
    cached = db.comps_get(key)
    if cached is not None:
        return cached
    comps = as24.fetch_comparables(car)
    db.comps_set(key, comps)
    time.sleep(random.uniform(1.5, 3.5))
    return comps


def process_url(url: str, search_id: int | None = None, notify: bool = True) -> dict | None:
    car = source_for(url).detail(url)
    if not car:
        return None
    return process_car(car, search_id, notify)


def process_car(car: dict, search_id: int | None = None, notify: bool = True) -> dict:
    s = db.get_settings()
    if notify and s.dealers_only and car.get("seller_type") == "private":
        return None  # particulier : ignoré (réglage « garages pros uniquement »)
    analysis = analyzer.analyze(car, comps_for(car), s)
    db.upsert_listing(car, analysis, search_id)
    row = db.get_listing(car["id"])
    if notify and s.telegram_enabled and not db.kv_get("paused", False) and not row["alerted"] \
            and analyzer.is_alert(analysis, s, car):
        if telegram.send_deal(row):
            db.x("UPDATE listings SET alerted=1 WHERE id=?", (car["id"],))
    return row


PRIORITY = ("toutes marques", "tout le marché")


def run_search(srow) -> int:
    """Les recherches « toutes marques » (triées plus récentes d'abord) passent en premier et plus en profondeur :
    c'est elles qui attrapent une annonce quelques minutes après sa mise en ligne."""
    new = 0
    prio = any(k in srow["name"].lower() for k in PRIORITY)
    src = source_for(srow["url"])
    try:
        results = src.search(srow["url"], pages=2) if (prio and src is as24) else src.search(srow["url"])
    except Exception as e:  # noqa: BLE001
        db.x("UPDATE searches SET last_run=?, last_error=? WHERE id=?", (time.time(), str(e)[:300], srow["id"]))
        log.exception("search %s", srow["name"])
        return 0
    s = db.get_settings()
    lo = s.hot_min_purchase_eur if srow["name"].startswith("🔥") else s.min_purchase_eur  # modèles gagnants : dès 3 000 €
    in_budget = [r for r in results if (not r.get("price") or lo <= r["price"] <= s.max_purchase_eur)
                 # déjà trop cher pour le marché allemand (évaluation AutoScout24) : aucune chance de marge
                 and r.get("price_label") not in ("increased-price", "high-price")]
    for r in in_budget[:(MAX_DETAILS_PER_SEARCH * 3 if prio else MAX_DETAILS_PER_SEARCH)]:
        old_price = db.seen_price(r["id"])
        if old_price is not None and old_price == r["price"]:
            continue
        price_drop = old_price is not None and r["price"] and r["price"] < old_price
        if price_drop:  # baisse de prix : on autorise une nouvelle alerte
            db.x("UPDATE listings SET alerted=0 WHERE id=?", (r["id"],))
        try:
            process_url(r["url"], srow["id"])
            new += 1
        except Exception:  # noqa: BLE001
            log.exception("detail %s", r["url"])
        db.mark_seen(r["id"], r["price"])
        time.sleep(random.uniform(2, 5))
    db.x("UPDATE searches SET last_run=?, last_count=?, last_error=NULL WHERE id=?",
         (time.time(), len(results), srow["id"]))
    return new


def reestimate_old(limit: int = 25, budget_s: float = 90) -> int:
    """Refait l'estimation de revente (nouvelle méthode) des annonces déjà en base, quelques-unes par passage."""
    start, n = time.time(), 0
    s = db.get_settings()
    for r in db.q("SELECT id, car, analysis FROM listings ORDER BY profit DESC"):
        if n >= limit or time.time() - start > budget_s:
            break
        a = json.loads(r["analysis"])
        if "closest" in (a.get("resale") or {}):
            continue
        car = json.loads(r["car"])
        try:
            a = analyzer.analyze(car, comps_for(car), s)
        except Exception:  # noqa: BLE001
            log.exception("réestimation %s", r["id"])
            continue
        c = a["costs"]
        db.x("UPDATE listings SET analysis=?, profit=?, roi=?, score=?, confidence=? WHERE id=?",
             (json.dumps(a, ensure_ascii=False), c["profit"], c["roi_pct"], a["score"], a["confidence"], r["id"]))
        n += 1
    if n:
        log.info("revente réestimée (annonces FR comparables) : %s annonces", n)
    return n


def scan_once(budget_s: float | None = None) -> int:
    """budget_s : temps max (s) pour tenir dans la durée d'un job GitHub Actions."""
    total = 0
    start = time.time()
    for srow in db.q("SELECT * FROM searches WHERE active=1 ORDER BY name LIKE '%Toutes marques%' DESC, name LIKE '🔥%' DESC, last_run IS NOT NULL, last_run"):
        if budget_s and time.time() - start > budget_s:
            log.info("budget de temps atteint, suite au prochain passage")
            break
        total += run_search(srow)
        time.sleep(random.uniform(3, 8))
    total += scan_mobilede_mail()
    reestimate_old(limit=20, budget_s=75)  # toujours un créneau, même si le budget des recherches est épuisé
    db.kv_set("last_scan", time.time())
    return total


def scan_mobilede_mail() -> int:
    from .sources import mobilede_mail
    n = 0
    for car in mobilede_mail.fetch_alerts():
        if db.seen_price(car["id"]) == car.get("price"):
            continue
        st = db.get_settings()
        lo = st.hot_min_purchase_eur if market.hot_label(car) else st.min_purchase_eur
        if car.get("price") and not lo <= car["price"] <= st.max_purchase_eur:
            continue
        if st.dealers_only and car.get("seller_type") == "private":
            continue
        try:
            process_car(car)
            n += 1
        except Exception:  # noqa: BLE001
            log.exception("mobile.de %s", car.get("url"))
        db.mark_seen(car["id"], car.get("price"))
    return n


def loop(stop: threading.Event) -> None:
    while not stop.is_set():
        try:
            n = scan_once()
            log.info("scan terminé : %s annonces analysées", n)
        except Exception:  # noqa: BLE001
            log.exception("scan")
        stop.wait(INTERVAL_MIN * 60 * random.uniform(0.85, 1.15))
