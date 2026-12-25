"""Coût de revient complet d'un import Allemagne -> France, et marge nette."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from datetime import date

from . import fiscal


def haversine_km(lat1, lon1, lat2, lon2) -> float:
    r = 6371
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


@dataclass
class Settings:
    """Hypothèses modifiables depuis le site (page Réglages)."""
    buyer_mode: str = "particulier"     # particulier | pro (assujetti TVA, n° TVA intracom)
    home_lat: float = 48.80              # Yvelines par défaut
    home_lon: float = 2.00
    transport_mode: str = "route"        # route (plaques export) | camion
    export_plates_eur: float = 90        # plaques + frais Zulassungsstelle
    export_insurance_eur: float = 130    # assurance plaques export (~1 mois)
    export_kfz_tax_eur: float = 25       # taxe auto allemande, 1 mois min.
    train_ticket_eur: float = 120        # aller simple pour aller chercher la voiture
    fuel_eur_per_km: float = 0.13        # carburant au km sur le trajet retour
    tolls_eur_per_km: float = 0.05       # péages (partie française)
    truck_base_eur: float = 250
    truck_eur_per_km: float = 0.85
    coc_eur: float = 150                 # si le vendeur ne le fournit pas
    ct_eur: float = 80                   # contrôle technique FR (> 4 ans)
    vin_report_eur: float = 25           # carVertical
    fr_plates_eur: float = 35            # plaques d'immatriculation françaises définitives
    fr_insurance_eur: float = 60         # assurance FR au tiers le temps de revendre (~1 mois)
    prep_base_eur: float = 250           # nettoyage, petites réparations, photos
    prep_per_year_eur: float = 60        # + par année d'âge
    resale_fees_eur: float = 60          # annonces LBC/LaCentrale, boost
    contingency_pct: float = 3.0         # imprévus en % du prix d'achat
    sale_discount_pct: float = 6.0       # écart prix affiché FR -> prix réellement encaissé
    min_profit_eur: float = 1500         # seuil d'alerte
    min_roi_pct: float = 8.0
    min_confidence: int = 50
    dealers_only: bool = True            # garages professionnels uniquement
    min_purchase_eur: float = 8000
    hot_min_purchase_eur: float = 3000   # modèles gagnants de l'étude de marché : budget ouvert dès 3 000 € (Wahid, 25/12)
    max_purchase_eur: float = 20000
    telegram_enabled: bool = True

    def to_dict(self):
        return asdict(self)


@dataclass
class CostBreakdown:
    purchase_price: float          # prix payé au vendeur
    price_basis: str               # "TTC (MwSt. incl.)", "HT export", "§25a"
    distance_km: float
    transport: float
    coc: float
    ct: float
    vin_report: float
    carte_grise: float             # taxe régionale + frais fixes (hors malus)
    malus: float
    prep: float
    resale_fees: float
    contingency: float
    vat_to_pay: float              # TVA FR à reverser (mode pro) ou TVA "neuf fiscalement"
    fr_plates: float
    fr_insurance: float
    total_cost: float
    resale_price: float            # prix de revente estimé (encaissé)
    profit: float
    roi_pct: float
    fiscal: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    lines: list[dict] = field(default_factory=list)   # détail groupé de tout ce qu'on paie en plus


def is_fiscally_new(first_reg: date, km: int, on: date) -> bool:
    return fiscal.months_between(first_reg, on) < 6 or km < 6000


def compute(*, price_gross: float, price_net: float | None, vat_deductible: bool, first_reg: date, km: int,
            co2: float | None, kw: float, mass_kg: float | None, fuel: str, hybrid: str | None,
            seller_is_dealer: bool, lat: float | None, lon: float | None, resale_listed: float | None,
            s: Settings, on: date | None = None, coc_provided: bool | None = None,
            distance_km: float | None = None) -> CostBreakdown:
    on = on or date.today()
    notes: list[str] = []

    # --- Distance & transport
    if distance_km:
        dist = float(distance_km)
    else:
        dist = haversine_km(lat, lon, s.home_lat, s.home_lon) * 1.25 if lat and lon else 750.0
    if not (lat and lon or distance_km):
        notes.append("Localisation inconnue : distance supposée 750 km.")
    if s.transport_mode == "camion":
        transport = s.truck_base_eur + s.truck_eur_per_km * dist
    else:
        transport = (s.export_plates_eur + s.export_insurance_eur + s.export_kfz_tax_eur + s.train_ticket_eur
                     + dist * (s.fuel_eur_per_km + s.tolls_eur_per_km * 0.5))

    # --- Fiscalité FR
    fr = fiscal.compute(first_reg, co2, kw, mass_kg, fuel, on=on, hybrid=hybrid)
    notes += fr.notes
    age_years = fr.months / 12

    coc = 0.0 if coc_provided else (s.coc_eur if (coc_provided is False or not seller_is_dealer) else s.coc_eur / 2)
    if coc_provided is None:
        notes.append("COC : à confirmer avec le vendeur (coût moyen provisionné)." if seller_is_dealer
                     else "Vendeur particulier : COC souvent absent, coût provisionné.")
    ct = s.ct_eur if fr.months > 48 else 0.0
    prep = s.prep_base_eur + s.prep_per_year_eur * age_years

    # --- Prix d'achat et TVA
    vat_to_pay = 0.0
    resale_gross = resale_listed * (1 - s.sale_discount_pct / 100) if resale_listed else 0.0
    new_fiscal = is_fiscally_new(first_reg, km, on)
    if s.buyer_mode == "pro" and vat_deductible and price_net:
        purchase = price_net
        basis = "HT (livraison intracom, autoliquidation TVA FR)"
        # Revente au régime normal : TVA 20 % sur le prix de vente total
        vat_to_pay = resale_gross - resale_gross / 1.2
    elif s.buyer_mode == "pro":
        purchase = price_gross
        basis = "TTC / TVA sur marge §25a"
        margin = max(resale_gross - purchase, 0)
        vat_to_pay = margin - margin / 1.2
    else:
        purchase = price_gross
        basis = "TTC (MwSt. incluse)" if vat_deductible else "Prix final (§25a ou particulier)"
        if new_fiscal:
            # Particulier achetant un véhicule "neuf fiscalement" : TVA FR 20 % sur le HT
            ht = price_net or price_gross / 1.19
            vat_to_pay = 0.20 * ht
            purchase = ht  # la TVA allemande doit être remboursée / non facturée
            notes.append("Véhicule NEUF FISCALEMENT (< 6 mois ou < 6 000 km) : TVA française 20 % à payer, "
                         "exiger une facture HT.")
    if s.buyer_mode == "particulier":
        notes.append("Mode particulier : acheter/revendre régulièrement = activité commerciale à déclarer.")

    contingency = purchase * s.contingency_pct / 100
    total = (purchase + transport + coc + ct + s.vin_report_eur + fr.regional_tax + fr.fixed_fees + fr.malus_total
             + prep + s.resale_fees_eur + contingency + vat_to_pay + s.fr_plates_eur + s.fr_insurance_eur)

    # Détail ligne par ligne (même somme que `total`, vérifié par les tests)
    L: list[dict] = []
    def add(group, label, amount, detail=""):
        if amount:
            L.append({"group": group, "label": label, "amount": round(amount), "detail": detail})
    add("Avant l'achat", "Rapport historique VIN (carVertical)", s.vin_report_eur, "Accidents, kilométrage, vol")
    if s.transport_mode == "camion":
        add("Rapatriement", "Transport sur camion", transport, f"{s.truck_base_eur:.0f} € + {s.truck_eur_per_km} €/km × {dist:.0f} km")
    else:
        add("Rapatriement", "Plaques d'export + frais", s.export_plates_eur, "Ausfuhrkennzeichen (bandeau rouge)")
        add("Rapatriement", "Assurance plaques export", s.export_insurance_eur, "Incluse avec les plaques export")
        add("Rapatriement", "Taxe auto allemande (1 mois min.)", s.export_kfz_tax_eur, "Kfz-Steuer")
        add("Rapatriement", "Billet aller pour chercher la voiture", s.train_ticket_eur, "Train / avion aller simple")
        add("Rapatriement", "Carburant retour", dist * s.fuel_eur_per_km, f"{dist:.0f} km × {s.fuel_eur_per_km} €/km")
        add("Rapatriement", "Péages (partie française)", dist * s.tolls_eur_per_km * 0.5, f"≈ moitié du trajet × {s.tolls_eur_per_km} €/km")
    add("Immatriculation en France", "Malus CO2 + masse", fr.malus_total,
        f"Barème {fr.grid_label} · brut {fr.co2_malus_raw + fr.mass_malus_raw} € − décote {fr.decote_pct} % ({fr.months} mois)")
    add("Immatriculation en France", "Taxe régionale Île-de-France", fr.regional_tax, f"{fr.cv} CV × {fr.cheval_eur:.2f} €")
    add("Immatriculation en France", "Frais fixes carte grise", fr.fixed_fees, "Taxe de gestion 11 € + acheminement 2,76 €")
    add("Immatriculation en France", "COC (certificat de conformité)", coc,
        "Si non fourni par le vendeur" + (" (moitié provisionnée : pro)" if coc and coc < s.coc_eur else ""))
    add("Immatriculation en France", "Contrôle technique français", ct, "Obligatoire au-delà de 4 ans")
    add("Immatriculation en France", "Plaques françaises", s.fr_plates_eur, "Plaques définitives")
    add("Immatriculation en France", "Quitus fiscal", 0, "Gratuit (occasion)")
    add("Revente", "Préparation / remise en état", prep, f"{s.prep_base_eur:.0f} € + {s.prep_per_year_eur:.0f} €/an × {age_years:.1f} ans")
    add("Revente", "Assurance le temps de revendre", s.fr_insurance_eur, "Au tiers, ~1 mois")
    add("Revente", "Annonces (Leboncoin, La Centrale…)", s.resale_fees_eur, "Options de visibilité")
    add("TVA", "TVA française", vat_to_pay, basis)
    add("Sécurité", f"Imprévus ({s.contingency_pct:g} % du prix)", contingency, "Pneus, petite réparation, contre-visite CT…")
    profit = resale_gross - total if resale_gross else 0.0
    roi = profit / total * 100 if total and resale_gross else 0.0
    return CostBreakdown(
        purchase_price=round(purchase), price_basis=basis, distance_km=round(dist), transport=round(transport),
        coc=round(coc), ct=round(ct), vin_report=s.vin_report_eur, carte_grise=round(fr.regional_tax + fr.fixed_fees),
        malus=fr.malus_total, prep=round(prep), resale_fees=s.resale_fees_eur, contingency=round(contingency),
        vat_to_pay=round(vat_to_pay), fr_plates=s.fr_plates_eur, fr_insurance=s.fr_insurance_eur, total_cost=round(total), resale_price=round(resale_gross),
        profit=round(profit), roi_pct=round(roi, 1), fiscal=asdict(fr), notes=notes, lines=L)
