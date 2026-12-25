"""Analyse complète d'une annonce : coûts, revente, négo, risques, checklist import (le memo = la Bible)."""
from __future__ import annotations

import re
from dataclasses import asdict
from datetime import date

from . import market, costs
from .sources import autoscout24 as as24

RED_FLAGS = [
    (r"unfall(wagen|schaden|fahrzeug)?\b(?!frei)", "Mention d'accident (Unfall)"),
    (r"\bexport\b|nur export|export only", "« Export only » : souvent sans garantie / défaut caché"),
    (r"gewerbe|händlerverkauf|nur an händler|haendler", "Vente réservée aux pros (Gewerbe/Händler) : sans garantie"),
    (r"ohne (garantie|gewährleistung)|keine garantie|gewährleistungsausschluss", "Sans garantie"),
    (r"motorschaden|motor defekt|getriebeschaden|kupplung defekt", "Défaut moteur / boîte"),
    (r"defekt|bastler|nicht fahrbereit|fahrbereit nicht", "Véhicule défectueux / non roulant"),
    (r"hagel", "Dégâts de grêle"),
    (r"\breimport\b|eu-?fahrzeug|eu-?neuwagen", "Réimport / véhicule UE (historique à vérifier)"),
    (r"\btaxi\b|mietwagen|autovermietung", "Ex-taxi / location"),
    (r"wasserschaden|überschwemm", "Dégâts des eaux"),
    (r"tacho ?(manipul|getauscht|defekt)|km-stand nicht|laufleistung nicht garantiert", "Kilométrage non garanti"),
]
GOOD_FLAGS = [
    (r"scheckheft|lückenlos", "Carnet d'entretien suivi"),
    (r"unfallfrei", "Annoncé sans accident"),
    (r"(hu|tüv) neu", "TÜV neuf"),
    (r"\bcoc\b|übereinstimmungsbescheinigung", "COC mentionné"),
    (r"garantie", "Garantie mentionnée"),
]


def scan_text(text: str) -> tuple[list[str], list[str]]:
    t = (text or "").lower()
    red = [label for rx, label in RED_FLAGS if re.search(rx, t)]
    good = [label for rx, label in GOOD_FLAGS if re.search(rx, t)]
    # "unfallfrei" ne doit pas déclencher l'alerte accident
    if "Annoncé sans accident" in good and "Mention d'accident (Unfall)" in red and not re.search(r"unfall(wagen|schaden)", t):
        red.remove("Mention d'accident (Unfall)")
    return red, good


def negotiation(car: dict, days: int | None) -> dict:
    price = car.get("price") or 0
    median = car.get("market_median_de")
    pct = 0.03 if car.get("seller_type") == "dealer" else 0.07
    if days is not None and days > 30:
        pct += 0.02
    if days is not None and days > 60:
        pct += 0.02
    if car.get("price_category") in (4, 5, 6):  # prix au-dessus du marché DE
        pct += 0.02
    anchor = min(price, median) if median else price
    target = round(anchor * (1 - pct), -1)
    opening = round(target * 0.96, -2)
    return {"target": target, "opening": opening, "pct": round(pct * 100, 1), "median_de": median,
            "rationale": f"{'Pro' if car.get('seller_type') == 'dealer' else 'Particulier'}, "
                         f"{days if days is not None else '?'} j en ligne, "
                         + (f"médiane marché DE {int(median):,} €".replace(",", " ") if median else "")}


def hu_months_left(hu: str | None, on: date) -> int | None:
    m = re.match(r"(\d{1,2})/(\d{4})", hu or "")
    if not m:
        return None
    return (int(m.group(2)) - on.year) * 12 + int(m.group(1)) - on.month


def checklist(car: dict, cb: costs.CostBreakdown, red: list[str], on: date) -> list[dict]:
    """Points du memo : statut ✓ ok / ⚠ alerte / ? à demander au vendeur."""
    reg = as24._reg_date(car["first_reg"]) or on
    new_fiscal = costs.is_fiscally_new(reg, int(car.get("km") or 0), on)
    hu_left = hu_months_left(car.get("hu_until"), on)
    items = [
        ("Statut fiscal « occasion » (> 6 mois ET > 6 000 km)", "warn" if new_fiscal else "ok",
         "NEUF FISCALEMENT : TVA FR 20 %" if new_fiscal else "Occasion fiscale"),
        ("VIN identique Teil I / Teil II / COC / voiture", "ask", "Demander photos des 2 Teile + VIN"),
        ("Zulassungsbescheinigung Teil II (titre de propriété)", "ask", "Original le jour J"),
        ("COC (certificat de conformité)", "ask", f"Sinon ~{int(cb.coc or 150)} € et délai"),
        ("Carnet / factures d'entretien (Scheckheft)", "ok" if car.get("full_service") else "ask",
         "Historique complet annoncé" if car.get("full_service") else "Demander le Scheckheft"),
        ("HU/TÜV valide pour le trajet (plaques export)",
         "ok" if (hu_left or 0) >= 2 else ("warn" if hu_left is not None else "ask"),
         f"TÜV jusqu'au {car.get('hu_until')}" if car.get("hu_until") else "Date du TÜV à demander"),
        ("Facture : § 25a (TVA sur marge) ou MwSt. ausweisbar", "ok" if car.get("seller_type") == "dealer" else "ask",
         "MwSt. ausweisbar (TVA récupérable pour un pro)" if car.get("vat_deductible") else
         ("Probablement § 25a" if car.get("seller_type") == "dealer" else "Particulier : contrat de vente (Kaufvertrag)")),
        ("Pas d'accident / pas d'« Export only » caché",
         "warn" if (car.get("had_accident") or red) else "ok",
         ", ".join(red) if red else ("Accident déclaré" if car.get("had_accident") else "Rien de suspect dans l'annonce")),
        ("Rapport VIN (carVertical) : km, accidents, vol", "ask", f"~{int(cb.vin_report)} € une fois le VIN obtenu"),
        ("Malus calculé (CO2 WLTP + masse du COC)",
         "ok" if car.get("co2") and car.get("mass_kg") else "warn",
         f"Malus estimé {cb.malus:,} €".replace(",", " ")
         + ("" if car.get("co2") else " (CO2 absent : à confirmer)")),
        ("Plaques export (Ausfuhrkennzeichen) ou livraison", "ask",
         "Le garage peut s'en charger" if car.get("seller_type") == "dealer" else "À faire soi-même à la Zulassungsstelle"),
        ("Garantie constructeur encore valable", "ask" if (cb.fiscal.get("months") or 99) < 60 else "ok",
         "À vérifier (transférable en France)" if (cb.fiscal.get("months") or 99) < 60 else "Hors garantie constructeur"),
    ]
    if car.get("country") == "NL":
        items += [("Compteur « NAP » (Nationale Auto Pas) logique", "ask", "Demander le rapport NAP (gratuit sur RDW/OVI avec la plaque)"),
                  ("Kentekenbewijs (carte d'immatriculation NL) + code de transfert", "ask", "Original + vrijwaringsbewijs remis à la vente"),
                  ("Plaques export NL (uitvoerkenteken) ou livraison", "info", "Le garage s'en charge en général ; BPM déjà incluse dans le prix")]
    if car.get("country") == "BE":
        items += [("Car-Pass (certificat kilométrique belge, obligatoire)", "ask", "Le vendeur doit le remettre : sinon vente annulable"),
                  ("Certificat d'immatriculation BE + certificat de conformité", "ask", "Les 2 volets originaux"),
                  ("Plaque export / plaque transit BE ou livraison", "info", "Plaque transit DIV, ou livraison par le garage")]
    items += [
        ("Délai carte grise : 1 mois après achat (sinon 135 €)", "info", "CT FR → quitus fiscal (SIE 78 par mail) → ANTS"),
    ]
    return [{"label": l, "status": s, "detail": d} for l, s, d in items]


def seller_message(car: dict, nego: dict) -> str:
    c = car.get("country") or "DE"
    if c == "BE" or c == "FR" or c == "LU":
        return (f"Bonjour,\n\nVotre véhicule {car['title']} ({car['url']}) m'intéresse, pour une immatriculation en France. "
                "Pourriez-vous m'envoyer :\n\n1. Le numéro de châssis (VIN)\n2. Photos du certificat d'immatriculation\n"
                "3. Le Car-Pass\n4. Le certificat de conformité (COC) est-il disponible ?\n5. Carnet / factures d'entretien\n"
                "6. Le véhicule est-il sans accident ? Défauts connus ?\n7. Facture avec TVA déductible ou régime de la marge ?\n"
                "8. Pouvez-vous livrer en France ou fournir une plaque export ? À quel prix ?\n\n"
                f"Si tout est en ordre je peux venir rapidement. Un prix de {int(nego['opening']):,} € serait-il possible ?\n\n"
                "Merci et bonne journée").replace(",", " ")
    if c != "DE" and c != "AT":
        return (f"Hello,\n\nI am interested in your car {car['title']} ({car['url']}) for export to France. "
                "Could you please send me:\n\n1. The VIN\n2. Photos of the registration papers (kentekenbewijs)\n"
                "3. NAP mileage report\n4. Is the COC (certificate of conformity) available?\n5. Service history\n"
                "6. Is the car accident-free? Any known defects?\n7. Invoice with deductible VAT or margin scheme?\n"
                "8. Can you provide export plates or deliver to France? At what price?\n\n"
                f"If everything is fine I can come quickly. Would {int(nego['opening']):,} € be possible?\n\n"
                "Thank you and kind regards").replace(",", ".")
    return seller_message_de(car, nego)


def seller_message_de(car: dict, nego: dict) -> str:
    return (
        f"Guten Tag,\n\nich interessiere mich für Ihr Fahrzeug {car['title']} ({car['url']}).\n"
        "Ich wohne in Frankreich und möchte das Fahrzeug nach Frankreich exportieren. Könnten Sie mir bitte "
        "vorab folgende Informationen bzw. Fotos schicken:\n\n"
        "1. Fahrgestellnummer (FIN)\n"
        "2. Fotos der Zulassungsbescheinigung Teil I und Teil II\n"
        "3. Ist die EG-Übereinstimmungsbescheinigung (COC-Papier) vorhanden?\n"
        "4. Scheckheft / Servicenachweise\n"
        "5. Letzter HU-Bericht (TÜV/DEKRA) – ist die HU noch mindestens 2 Monate gültig?\n"
        "6. Ist das Fahrzeug unfallfrei? Gibt es bekannte Mängel?\n"
        "7. Wird die Rechnung differenzbesteuert nach § 25a UStG oder mit ausgewiesener MwSt. erstellt?\n"
        "8. Können Sie Ausfuhrkennzeichen besorgen oder das Fahrzeug nach Frankreich liefern? Zu welchem Preis?\n\n"
        f"Bei positiver Prüfung könnte ich kurzfristig kommen. Wäre ein Preis von {int(nego['opening']):,} € "
        "möglich?\n\nVielen Dank und freundliche Grüße".replace(",", ".")
    )


def score(cb: costs.CostBreakdown, resale: dict, red: list[str], car: dict) -> tuple[int, int]:
    """(score 0-100 pour trier, confiance 0-100)."""
    conf = resale.get("confidence", 0)
    if not car.get("co2"):
        conf -= 15
    if not car.get("mass_kg"):
        conf -= 5
    conf -= 10 * len(red)
    conf = max(0, min(100, conf))
    profit_pts = max(0, min(60, cb.profit / 100))          # 6 000 € de marge = 60 pts
    roi_pts = max(0, min(25, cb.roi_pct))                   # 25 % de ROI = 25 pts
    sc = int(profit_pts + roi_pts + conf * 0.15 - 8 * len(red))
    return max(0, min(100, sc)), conf


def analyze(car: dict, comps: list[dict], s: costs.Settings, on: date | None = None) -> dict:
    on = on or date.today()
    return analyze_with_resale(car, as24.estimate_resale(car, comps, on), s, on)


def analyze_with_resale(car: dict, resale: dict, s: costs.Settings, on: date | None = None) -> dict:
    """Tout le calcul à partir d'une estimation de revente déjà faite (sert aussi à recalculer sans réseau)."""
    on = on or date.today()
    reg = as24._reg_date(car["first_reg"]) or on
    red, good = scan_text(car.get("description", "") + " " + car.get("title", ""))
    if car.get("had_accident"):
        red.insert(0, "Accident déclaré par le vendeur")
    if car.get("damage"):
        red.append("Dommages déclarés")
    co2 = car.get("co2")
    co2_estimated = False
    if not co2 and car.get("fuel") != "electric" and car.get("kw"):
        # estimation prudente si non renseigné (à confirmer avec le COC)
        base = {"diesel": 95, "hybrid_petrol": 60, "hybrid_diesel": 55}.get(car.get("fuel"), 100)
        co2 = base + 0.42 * car["kw"]
        co2_estimated = True
    hybrid = "phev" if car.get("fuel") in ("hybrid_petrol", "hybrid_diesel") and "plug" in (car.get("description") or "").lower() \
        else ("hev" if car.get("fuel") in ("hybrid_petrol", "hybrid_diesel") else None)
    def _costs(price):
        net = car.get("price_net")
        if net and car.get("price"):
            net = net * price / car["price"]
        return costs.compute(
            price_gross=price, price_net=net, vat_deductible=car.get("vat_deductible", False),
            first_reg=reg, km=int(car.get("km") or 0), co2=co2, kw=car.get("kw") or 0, mass_kg=car.get("mass_kg"),
            fuel=car.get("fuel", "petrol"), hybrid=hybrid, seller_is_dealer=car.get("seller_type") == "dealer",
            lat=car.get("lat"), lon=car.get("lon"), resale_listed=resale.get("estimate"), s=s, on=on)
    cb = _costs(car.get("price") or 0)
    if not car.get("mass_kg") and reg.year >= 2022 and car.get("fuel") != "electric":
        cb.notes.insert(0, "Masse inconnue : malus masse non compté (demander le COC, ~1 500 kg+ = malus).")
    if co2_estimated:
        cb.notes.insert(0, f"CO2 absent de l'annonce : estimé à {int(co2)} g/km (demander le COC).")
    days = as24.days_online(car)
    nego = negotiation(car, days)
    # bénéfice si la négo aboutit : tout est recalculé au prix cible (imprévus, TVA… suivent le prix)
    profit_nego = _costs(nego["target"]).profit if cb.resale_price and nego.get("target") else cb.profit
    sc, conf = score(cb, resale, red, car)
    hot = market.hot_label(car)
    if hot:
        sc = min(100, sc + 8)  # priorité aux modèles qui se revendent vite en France
    return {
        "costs": asdict(cb), "resale": resale, "red_flags": red, "good_flags": good, "negotiation": nego,
        "profit_after_nego": round(profit_nego), "days_online": days, "score": sc, "confidence": conf,
        "co2_used": round(co2) if co2 else None, "co2_estimated": co2_estimated,
        "checklist": checklist(car, cb, red, on), "seller_message": seller_message(car, nego),
        "hot": hot,  # modèle gagnant selon l'étude de marché DE→FR
    }


VERDICTS = [  # (marge mini €, rentabilité mini %, libellé, couleur, emoji)
    (3000, 12, "Excellente affaire", "#047857", "🟢"),
    (2000, 8, "Très bonne affaire", "#16a34a", "🟢"),
    (1000, 4, "Bonne affaire", "#65a30d", "🟡"),
    (0, -1e9, "Affaire correcte", "#ca8a04", "🟠"),
]


def verdict(profit: float, roi: float, confidence: int | None = None) -> dict:
    if confidence is not None and confidence < 35 and profit > 0:
        return {"label": "À vérifier (estimation incertaine)", "color": "#64748b", "emoji": "⚪", "rank": 1}
    for p, r, label, color, emoji in VERDICTS:
        if profit >= p and roi >= r:
            return {"label": label, "color": color, "emoji": emoji, "rank": len(VERDICTS) - VERDICTS.index((p, r, label, color, emoji))}
    return {"label": "Mauvaise affaire", "color": "#b91c1c", "emoji": "🔴", "rank": 0}


HOT_PROFIT_FACTOR = 2 / 3  # modèle gagnant (revente rapide) : alerte dès 2/3 du seuil (1 000 € au lieu de 1 500 €)


def is_alert(a: dict, s: costs.Settings, car: dict) -> bool:
    c = a["costs"]
    k = HOT_PROFIT_FACTOR if a.get("hot") else 1
    return (c["profit"] >= s.min_profit_eur * k and c["roi_pct"] >= s.min_roi_pct * k and a["confidence"] >= s.min_confidence
            and (s.hot_min_purchase_eur if a.get("hot") else s.min_purchase_eur) <= (car.get("price") or 0) <= s.max_purchase_eur
            and not (s.dealers_only and car.get("seller_type") == "private")
            and not any("Défaut" in f or "défectueux" in f for f in a["red_flags"]))
