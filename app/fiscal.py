"""Fiscalité française d'un VO importé : malus CO2, malus masse, décote, puissance fiscale, carte grise.

Sources (vérifiées déc. 2026) :
- service-public.fr F35947 (malus CO2) et F35950 (malus masse)
- grilles 2017-2019 : barèmes publiés (motor1, cartegrise.com, caroom)
- cheval fiscal IDF : 54,95 € + majoration IDFM (14 € en 2026 à partir du 1er mars, 12 € en 2027)
Règle : on applique le barème de l'ANNÉE DE 1re IMMATRICULATION À L'ÉTRANGER, puis la décote par mois.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

# Séquence "ancienne" (barèmes 2020 -> 2023), valeur pour chaque gramme à partir du 1er gramme taxé.
SEQ_A = [50, 75, 100, 125, 150, 170, 190, 210, 230, 240, 260, 280, 310, 330, 360, 400, 450, 540, 650, 740,
         818, 898, 983, 1074, 1172, 1276, 1386, 1504, 1629, 1761, 1901, 2049, 2205, 2370, 2544, 2726, 2918,
         3119, 3331, 3552, 3784, 4026, 4279, 4543, 4818, 5105, 5404, 5715, 6039, 6375, 6724, 7086, 7462,
         7851, 8254, 8671, 9103, 9550, 10011, 10488, 10980, 11488, 12012, 12552, 13109, 13682, 14273, 14881,
         15506, 16149, 16810, 17490, 18188, 18905, 19641, 20396, 21171, 21966, 22781, 23616, 24472, 25349,
         26247, 27166, 28107, 29070, 30056, 31063, 32094, 33147, 34224, 35324, 36447, 37595, 38767, 39964,
         41185, 42431, 43703, 45000, 46323, 47672, 49047]
# Séquence "nouvelle" (barèmes 2024 -> 2026)
SEQ_B = SEQ_A[:48] + [6126, 6537, 7248, 7959, 8770, 9681, 10692, 11803, 13014, 14325, 15736, 17247, 18858,
                      20569, 22380, 24291, 26302, 28413, 30624, 32935, 35346, 37857, 40468, 43179, 45990,
                      48901, 51912, 55023, 58134, 61245, 64356, 67467, 70578, 73689, 76800, 79911]
assert SEQ_B[47] == 5715

# Grilles explicites 2017-2019 (NEDC)
_G2019 = [35, 40, 45, 50, 55, 60, 65, 70, 75, 80, 85, 90, 113, 140, 173, 210, 253, 300, 353, 410, 473, 540, 613,
          690, 773, 860, 953, 1050, 1101, 1153, 1260, 1373, 1490, 1613, 1740, 1873, 2010, 2153, 2300, 2453, 2610,
          2773, 2940, 3113, 3290, 3473, 3660, 3756, 3853, 4050, 4253, 4460, 4673, 4890, 5113, 5340, 5573, 5810,
          6053, 6300, 6553, 6810, 7073, 7340, 7613, 7890, 8173, 8460, 8753, 9050, 9353, 9660, 9973, 10290]
_G2018 = [50, 53, 60, 73, 90, 113, 140, 173, 210, 253, 300, 353, 410, 473, 540, 613, 690, 773, 860, 953, 1050,
          1153, 1260, 1373, 1490, 1613, 1740, 1873, 2010, 2153, 2300, 2453, 2610, 2773, 2940, 3113, 3290, 3473,
          3660, 3853, 4050, 4253, 4460, 4673, 4890, 5113, 5340, 5573, 5810, 6053, 6300, 6553, 6810, 7073, 7340,
          7613, 7890, 8173, 8460, 8753, 9050, 9353, 9660, 9973, 10290]
_G2017 = _G2018[:64]  # 127 g -> 190 g, même progression ; plafond 10 000 € dès 191 g


@dataclass
class Grid:
    label: str
    start_g: int            # 1er gramme taxé
    values: list[int]       # montant pour start_g, start_g+1, ...
    cap: int                # montant au-delà du dernier gramme listé
    approx: bool = False

    def amount(self, co2: float) -> int:
        g = int(round(co2))
        if g < self.start_g:
            return 0
        i = g - self.start_g
        return self.values[i] if i < len(self.values) else self.cap


# Barème par tranches 2015-2016 (approximatif, véhicules ≥ 120 mois donc décote ≥ 64 %)
def _steps_2015() -> Grid:
    steps = [(131, 135, 150), (136, 140, 250), (141, 145, 500), (146, 150, 900), (151, 155, 1600),
             (156, 175, 2200), (176, 180, 3000), (181, 185, 3600), (186, 190, 4000), (191, 200, 6500)]
    vals = []
    for lo, hi, v in steps:
        vals += [v] * (hi - lo + 1)
    return Grid("2015-2016 (NEDC, approx.)", 131, vals, 8000, approx=True)


def co2_grid(first_reg: date) -> Grid | None:
    y, m = first_reg.year, first_reg.month
    if y < 2015:
        return None  # malus nul
    if y in (2015, 2016):
        return _steps_2015()
    if y == 2017:
        return Grid("2017 (NEDC)", 127, _G2017, 10000)
    if y == 2018:
        return Grid("2018 (NEDC)", 120, _G2018, 10500)
    if y == 2019:
        return Grid("2019 (NEDC)", 117, _G2019, 10500)
    if y == 2020 and m <= 2:
        return Grid("janv-fév 2020 (NEDC)", 110, SEQ_A[:75], 20000)
    if y == 2020:
        return Grid("mars-déc 2020 (WLTP)", 138, SEQ_A[:75], 20000)
    if y == 2021:
        return Grid("2021 (WLTP)", 133, SEQ_A[:86], 30000)
    if y == 2022:
        return Grid("2022 (WLTP)", 128, SEQ_A[:96], 40000)
    if y == 2023:
        return Grid("2023 (WLTP)", 123, SEQ_A[:103], 50000)
    if y == 2024 or (y == 2025 and m <= 2):
        return Grid("janv 2024-fév 2025 (WLTP)", 118, SEQ_B[:76], 60000)
    if y == 2025:
        return Grid("mars-déc 2025 (WLTP)", 113, SEQ_B[:80], 70000)
    return Grid("2026+ (WLTP)", 108, SEQ_B[:84], 80000)


def mass_bands(first_reg: date) -> list[tuple[int, int]]:
    """(début de tranche en kg, €/kg). Vide = pas de malus masse."""
    y = first_reg.year
    if y < 2022:
        return []
    if y in (2022, 2023):
        return [(1800, 10)]
    if y in (2024, 2025):
        return [(1600, 10), (1800, 15), (1900, 20), (2000, 25), (2100, 30)]
    return [(1500, 10), (1700, 15), (1800, 20), (1900, 25), (2000, 30)]


CAP_TOTAL = {2022: 40000, 2023: 50000, 2024: 60000, 2025: 70000}

DECOTE = [(3, 3), (6, 6), (9, 9), (12, 12), (18, 16), (24, 20), (36, 28), (48, 33), (60, 38), (72, 43), (84, 48),
          (96, 53), (108, 58), (120, 64), (132, 70), (144, 76), (156, 82), (168, 88), (180, 94)]


def months_between(start: date, end: date) -> int:
    m = (end.year - start.year) * 12 + (end.month - start.month)
    if end.day < start.day:
        m -= 1
    return max(m, 0)


def decote_pct(months: int) -> int:
    if months <= 0:
        return 0
    for upto, pct in DECOTE:
        if months <= upto:
            return pct
    return 100


def mass_malus_raw(mass_kg: float, bands: list[tuple[int, int]]) -> int:
    total = 0
    mass = int(round(mass_kg))
    for i, (lo, rate) in enumerate(bands):
        hi = bands[i + 1][0] - 1 if i + 1 < len(bands) else 10 ** 6
        if mass >= lo:
            total += (min(mass, hi) - lo + 1) * rate
    return total


def fiscal_hp(co2: float, kw: float) -> int:
    """Puissance administrative (formule depuis 2020 pour les véhicules importés UE)."""
    if not kw:
        return 0
    return max(1, round((co2 or 0) / 45 + (kw / 40) ** 1.6))


def cheval_price(on: date, region_base: float = 54.95) -> float:
    """Prix du cheval fiscal Île-de-France à une date (base régionale + majoration IDFM)."""
    if on < date(2026, 3, 1):
        maj = 0.0
    elif on.year == 2026:
        maj = 14.0
    else:
        maj = 12.0  # annoncé pour 2027 (révisable par IDFM)
    return region_base + maj


@dataclass
class FiscalResult:
    months: int
    decote_pct: int
    grid_label: str
    co2_malus_raw: int
    mass_malus_raw: int
    malus_total: int
    cv: int
    cheval_eur: float
    regional_tax: float
    fixed_fees: float
    carte_grise_total: float
    notes: list[str] = field(default_factory=list)


def compute(first_reg: date, co2: float | None, kw: float, mass_kg: float | None, fuel: str,
            on: date | None = None, hybrid: str | None = None) -> FiscalResult:
    """fuel: 'electric', 'petrol', 'diesel', 'hybrid', 'phev', ... hybrid: None|'hev'|'phev'."""
    on = on or date.today()
    notes: list[str] = []
    months = months_between(first_reg, on)
    dec = decote_pct(months)
    electric = fuel in ("electric",)
    co2v = 0 if electric else (co2 or 0)

    grid = co2_grid(first_reg)
    co2_raw = 0
    label = "aucun (1re immat. avant 2015)"
    if grid and not electric:
        co2_raw = grid.amount(co2v)
        label = grid.label
        if grid.approx:
            notes.append("Barème malus 2015-2016 approximatif : vérifier sur simulateur.")
    if co2 is None and not electric:
        notes.append("CO2 non indiqué : malus estimé, à confirmer avec le COC.")

    mass_raw = 0
    if mass_kg and not electric:
        m = mass_kg
        if hybrid == "hev":
            m -= 100
        elif hybrid == "phev":
            m -= min(200, 0.15 * mass_kg)
        mass_raw = mass_malus_raw(m, mass_bands(first_reg))

    cap = CAP_TOTAL.get(first_reg.year, 80000 if first_reg.year >= 2026 else 10 ** 9)
    malus = min(co2_raw + mass_raw, cap)
    malus = int(round(malus * (100 - dec) / 100))

    cv = fiscal_hp(co2v, kw)
    ch = cheval_price(on)
    if months >= 120:
        ch = ch / 2
        notes.append("Véhicule de 10 ans ou plus : taxe régionale IDF divisée par 2.")
    regional = round(cv * ch, 2)
    fixed = 11 + 2.76
    return FiscalResult(months, dec, label, co2_raw, mass_raw, malus, cv, ch, regional, fixed,
                        round(regional + fixed + malus, 2), notes)
