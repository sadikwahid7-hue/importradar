import json
from datetime import date
from pathlib import Path

from app import fiscal, costs, analyzer
from app.sources import autoscout24 as as24

FX = Path(__file__).parent / "fixtures"


def load(name):
    return json.loads((FX / name).read_text())


# ---------- barèmes officiels (service-public.fr)
def test_co2_grids_match_official_values():
    assert fiscal.co2_grid(date(2026, 5, 1)).amount(107) == 0
    assert fiscal.co2_grid(date(2026, 5, 1)).amount(108) == 50
    assert fiscal.co2_grid(date(2026, 5, 1)).amount(150) == 4279
    assert fiscal.co2_grid(date(2026, 5, 1)).amount(191) == 79911
    assert fiscal.co2_grid(date(2026, 5, 1)).amount(250) == 80000
    assert fiscal.co2_grid(date(2025, 6, 1)).amount(192) == 67467
    assert fiscal.co2_grid(date(2025, 6, 1)).amount(193) == 70000
    assert fiscal.co2_grid(date(2025, 1, 1)).amount(193) == 55023   # janv-fév 2025 = grille 2024
    assert fiscal.co2_grid(date(2024, 6, 1)).amount(194) == 60000
    assert fiscal.co2_grid(date(2023, 6, 1)).amount(225) == 49047
    assert fiscal.co2_grid(date(2023, 6, 1)).amount(226) == 50000
    assert fiscal.co2_grid(date(2022, 6, 1)).amount(223) == 39964
    assert fiscal.co2_grid(date(2021, 6, 1)).amount(218) == 29070
    assert fiscal.co2_grid(date(2021, 6, 1)).amount(219) == 30000
    assert fiscal.co2_grid(date(2020, 6, 1)).amount(203) == 13682  # exemple caradisiac
    assert fiscal.co2_grid(date(2020, 1, 15)).amount(140) == 1901
    assert fiscal.co2_grid(date(2020, 1, 15)).amount(173) == 12552
    assert fiscal.co2_grid(date(2019, 6, 1)).amount(191) == 10500
    assert fiscal.co2_grid(date(2019, 6, 1)).amount(190) == 10290
    assert fiscal.co2_grid(date(2018, 6, 1)).amount(184) == 10290
    assert fiscal.co2_grid(date(2017, 6, 1)).amount(190) == 9973
    assert fiscal.co2_grid(date(2017, 6, 1)).amount(191) == 10000
    assert fiscal.co2_grid(date(2014, 6, 1)) is None


def test_mass_malus_official_example():
    # service-public : 1 950 kg en 2026 -> 6 775 €
    assert fiscal.mass_malus_raw(1950, fiscal.mass_bands(date(2026, 3, 3))) == 6775
    assert fiscal.mass_malus_raw(1799, fiscal.mass_bands(date(2023, 1, 1))) == 0
    assert fiscal.mass_malus_raw(1900, fiscal.mass_bands(date(2023, 1, 1))) == 1010
    assert fiscal.mass_bands(date(2021, 1, 1)) == []


def test_decote():
    assert fiscal.decote_pct(34) == 28      # exemple du memo
    assert fiscal.decote_pct(181) == 100
    assert fiscal.decote_pct(2) == 3


def test_fiscal_compute_and_cv():
    r = fiscal.compute(date(2022, 7, 1), co2=150, kw=135, mass_kg=1660, fuel="petrol", on=date(2026, 12, 21))
    assert r.months == 53 and r.decote_pct == 38
    assert r.co2_malus_raw == 983            # grille 2022, 150 g
    assert r.mass_malus_raw == 0             # < 1 800 kg en 2022
    assert r.malus_total == round(983 * 0.62)
    assert r.cv == round(150 / 45 + (135 / 40) ** 1.6)
    assert r.cheval_eur == 68.95


# ---------- parsing AutoScout24
def test_parse_search_and_detail():
    rows = as24.parse_search(load("as24_de_search.json"))
    assert len(rows) == 20 and rows[0]["price"] and rows[0]["url"].startswith("https://www.autoscout24.de/")
    car = as24.parse_detail(load("as24_detail.json"), "https://x")
    assert car["price"] == 28990 and car["price_net"] == 24361 and car["vat_deductible"]
    assert car["kw"] == 135 and car["mass_kg"] == 1660 and car["first_reg"] == "2022-07-01"
    assert car["seller_type"] == "dealer" and car["lat"] and car["market_median_de"] == 28600
    assert "mmmv=13%7C1641" in as24.comparables_url(car)


def test_full_analysis():
    car = as24.parse_detail(load("as24_detail.json"), "https://x")
    comps = as24.parse_comparables(load("as24_fr_search.json"))
    assert len(comps) >= 15
    a = analyzer.analyze(car, comps, costs.Settings(), on=date(2026, 12, 21))
    c = a["costs"]
    assert c["resale_price"] > 0 and c["total_cost"] > car["price"]
    assert a["co2_estimated"] is True
    assert a["negotiation"]["target"] < car["price"]
    assert "Fahrgestellnummer" in a["seller_message"]
    assert any(i["status"] == "ask" for i in a["checklist"])


def test_red_flags():
    red, good = analyzer.scan_text("Unfallfrei, Scheckheft gepflegt")
    assert red == [] and "Annoncé sans accident" in good
    red, _ = analyzer.scan_text("Nur Export / Gewerbe, Motorschaden")
    assert len(red) >= 2


def test_pro_mode_vat():
    s = costs.Settings(buyer_mode="pro")
    cb = costs.compute(price_gross=11900, price_net=10000, vat_deductible=True, first_reg=date(2020, 6, 1), km=80000,
                       co2=120, kw=100, mass_kg=1400, fuel="petrol", hybrid=None, seller_is_dealer=True,
                       lat=48.1, lon=11.5, resale_listed=16000, s=s, on=date(2026, 12, 21))
    assert cb.purchase_price == 10000
    assert cb.vat_to_pay == round(16000 * 0.94 * (1 - 1 / 1.2))


def test_kleinanzeigen_parsing_and_analysis():
    from app.sources import kleinanzeigen as ka
    rows = ka.parse_search((FX / "ka_search.html").read_text())
    assert len(rows) >= 20 and rows[0]["id"].startswith("ka-") and rows[0]["price"]
    car = ka.parse_detail((FX / "ka_detail.html").read_text(), "https://www.kleinanzeigen.de/s-anzeige/x/3212593565-216-4715")
    assert car["price"] == 3990 and car["hp"] == 102 and car["km"] == 150000 and car["first_reg"] == "1995-07-01"
    assert car["lat"] and car["seller_type"] == "dealer" and car["images"]
    assert "/lst/bmw/3er?" in as24.comparables_url(car)
    a = analyzer.analyze(car, [], costs.Settings(), on=date(2026, 12, 21))
    assert a["costs"]["malus"] == 0  # avant 2015
