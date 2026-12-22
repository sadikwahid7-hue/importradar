"""mobile.de via ses alertes e-mail officielles (« Suchauftrag »).

mobile.de bloque les robots : on ne visite pas le site. On lit les e-mails d'alerte que mobile.de
t'envoie (IMAP, mot de passe d'application Gmail) et on analyse chaque annonce comme les autres.
Le format exact des e-mails est calibré sur un vrai exemple : voir tests/fixtures/mobilede_*.eml.
"""
from __future__ import annotations

import email
import email.policy
import html as htmlmod
import imaplib
import time
import logging
import os
import re
from datetime import date, timedelta
from urllib.parse import parse_qs, unquote, urlparse

from .. import db

log = logging.getLogger("mobilede")

MAKES = ["Mercedes-Benz", "Land Rover", "Alfa Romeo", "Aston Martin", "Rolls-Royce", "BMW", "Audi", "Volkswagen", "VW",
         "Porsche", "Skoda", "Seat", "Cupra", "Opel", "Ford", "Toyota", "Volvo", "Mini", "MINI", "Peugeot", "Renault",
         "Citroen", "Citroën", "Fiat", "Hyundai", "Kia", "Mazda", "Nissan", "Tesla", "Jaguar", "Lexus", "Dacia", "Smart",
         "Jeep", "Maserati", "Ferrari", "Lamborghini", "Bentley", "Honda", "Suzuki", "Mitsubishi", "Subaru", "DS"]
FUELS = [("elektro", "electric", "e"), ("plug-in", "hybrid_petrol", "2"), ("hybrid", "hybrid_petrol", "2"),
         ("diesel", "diesel", "d"), ("benzin", "petrol", "b"), ("autogas", "lpg", "l"), ("lpg", "lpg", "l"), ("erdgas", "cng", "c")]
LINK_RE = re.compile(r'<a\b[^>]*href="([^"]+)"[^>]*>(.*?)</a>', re.S | re.I)


def listing_id(url: str) -> str | None:
    """Retrouve l'id d'annonce dans un lien direct ou un lien de suivi (redirection encodée)."""
    u = unquote(unquote(htmlmod.unescape(url)))
    m = re.search(r"mobile\.de/[^\s\"']*?(?:details\.html\?(?:[^\s\"']*&)?id=|/fahrzeuge/details/|[?&]id=)(\d{6,})", u)
    if m:
        return m.group(1)
    q = parse_qs(urlparse(u).query)
    for k in ("id", "adId", "ad_id", "listingId"):
        if k in q and q[k][0].isdigit() and len(q[k][0]) >= 6:
            return q[k][0]
    return None


def _text(fragment: str) -> str:
    t = re.sub(r"<(style|script)\b.*?</\1>", " ", fragment, flags=re.S | re.I)
    t = re.sub(r"<br\s*/?>|</(p|div|td|tr|li|h\d)>", "\n", t, flags=re.I)
    return htmlmod.unescape(re.sub(r"[ \t\u00a0]+", " ", re.sub(r"<[^>]+>", " ", t)))


def _model_slug(make: str, rest: str) -> str:
    r = rest.strip()
    if make == "BMW":
        m = re.match(r"(M?\d)\d{2}|([XZi]\d)|(M\d)", r)
        if m:
            g = m.group(1) or ""
            if g and g[0].isdigit():
                return f"{g[0]}er"
            return (m.group(2) or m.group(3) or "").lower()
    if make == "Mercedes-Benz":
        m = re.match(r"(AMG )?(GLA|GLB|GLC|GLE|GLS|CLA|CLS|EQA|EQB|EQC|EQE|EQS|SL|[ABCEGSV])\b", r)
        if m:
            cls = m.group(2)
            return f"{cls.lower()}-klasse" if len(cls) == 1 else cls.lower()
    first = re.split(r"[\s,/|]+", r)[0] if r else ""
    return first.lower()


PRICE_RE = re.compile(r"^(\d{1,3}(?:\.\d{3})+|\d{3,6})\s?€$")
SPEC_RE = re.compile(r"\b(\d{2})/((?:19|20)\d{2}),\s*([\d.]+)\s?km")


def resolve(url: str) -> str:
    """Lien de suivi click.news.mobile.de → adresse finale (lecture de la redirection, sans ouvrir mobile.de)."""
    import httpx
    u = htmlmod.unescape(url)
    logging.getLogger("httpx").setLevel(logging.WARNING)  # ne pas publier les liens de suivi dans les journaux
    try:
        for _ in range(4):
            if listing_id(u) or "click." not in urlparse(u).netloc:
                break
            r = httpx.get(u, follow_redirects=False, timeout=10, headers={"User-Agent": "Mozilla/5.0"})
            loc = r.headers.get("location")
            if not loc:
                break
            u = loc
    except httpx.HTTPError:
        pass
    finally:
        logging.getLogger("httpx").setLevel(logging.INFO)
    return u


def _clean_url(u: str) -> str:
    p = urlparse(u)
    keep = {k: v[0] for k, v in parse_qs(p.query).items() if k == "id"}
    return f"{p.scheme}://{p.netloc}{p.path}" + (f"?id={keep['id']}" if keep else "")


def parse_email(html_body: str, resolver=resolve) -> list[dict]:
    """Alerte « Neue Fahrzeuge zu deiner Suche » : pour chaque voiture, un lien titre, un lien prix,
    un lien « Details anzeigen » puis une ligne « 10/2024, 29.300 km, 85 kW (116 PS), Benzin, … g CO₂/km »."""
    links = [(m.start(), m.end(), m.group(1), _text(m.group(2)).strip()) for m in LINK_RE.finditer(html_body)]
    prices = [i for i, l in enumerate(links) if PRICE_RE.match(l[3])]
    out: dict[str, dict] = {}
    for k, i in enumerate(prices):
        title = next((links[j][3] for j in range(i - 1, max(i - 3, -1), -1) if links[j][3] and not PRICE_RE.match(links[j][3])), "")
        end = links[prices[k + 1]][0] if k + 1 < len(prices) else len(html_body)
        block = re.sub(r"\s+", " ", _text(html_body[links[i][0]:end]))
        spec = SPEC_RE.search(block)
        if not (title and spec):
            continue
        href = next((links[j][2] for j in range(i + 1, min(i + 3, len(links))) if "Details" in links[j][3]), links[i][2])
        final = resolver(href) if resolver else href
        lid = listing_id(final)
        if not lid:
            import hashlib
            lid = "h" + hashlib.sha1(f"{title}|{links[i][3]}|{spec.group(0)}".encode()).hexdigest()[:10]
        car = parse_block(lid, title.rstrip(". …"), f"{links[i][3]} EZ {spec.group(1)}/{spec.group(2)} {block}")
        if car:
            if not lid.isdigit() or "mobile.de/" in final:
                car["url"] = _clean_url(final)  # adresse réelle de l'annonce, sans paramètres de suivi
            co2 = re.search(r"(\d{1,3})\s?g CO", block)
            car["co2"] = int(co2.group(1)) if co2 else None
            car["seller_type"] = "dealer"
            out[lid] = car
    return list(out.values())


def parse_block(lid: str, title: str, block: str) -> dict | None:
    flat = re.sub(r"\s+", " ", block)
    title = title or flat[:80]
    price = re.search(r"(\d{1,3}(?:[.\s]\d{3})+|\d{3,6})\s?€", flat)
    km = re.search(r"(\d{1,3}(?:[.\s]\d{3})+|\d{1,6})\s?km\b", flat)
    ez = re.search(r"(?:EZ|Erstzulassung)\s*:?\s*(\d{2})/(\d{4})", flat) or re.search(r"\b(\d{2})/((?:19|20)\d{2})\b", flat)
    kw = re.search(r"(\d{2,3})\s?kW", flat)
    ps = re.search(r"(\d{2,4})\s?PS", flat)
    if not (price and ez):
        return None
    make = next((m for m in MAKES if re.search(rf"\b{re.escape(m)}\b", title, re.I)), None) or \
        next((m for m in MAKES if re.search(rf"\b{re.escape(m)}\b", flat, re.I)), "")
    make = {"VW": "Volkswagen", "MINI": "Mini", "Citroën": "Citroen"}.get(make, make)
    rest = re.split(re.escape(make), title, maxsplit=1, flags=re.I)[-1] if make else title
    if make:
        rest = re.sub(rf"^[\W_]*{re.escape(make)}\b[\W_]*", "", rest, flags=re.I)
    fuel = next(((f, c) for k, f, c in FUELS if k in flat.lower()), ("petrol", "b"))
    kw_v = int(kw.group(1)) if kw else (round(int(ps.group(1)) * 0.7355) if ps else None)
    num = lambda s: int(re.sub(r"[^\d]", "", s))  # noqa: E731
    return {
        "source": "mobile.de (alerte e-mail)", "id": f"mde-{lid}",
        "url": f"https://suchen.mobile.de/fahrzeuge/details.html?id={lid}", "title": title.strip()[:120],
        "make": make, "model": _model_slug(make, rest), "model_group": _model_slug(make, rest),
        "make_id": None, "model_id": None, "version": rest.strip()[:60],
        "first_reg": date(int(ez.group(2)), int(ez.group(1)), 1).isoformat(),
        "km": num(km.group(1)) if km else None, "kw": kw_v, "hp": round(kw_v / 0.7355) if kw_v else None,
        "fuel": fuel[0], "fuel_code": fuel[1], "fuel_label": fuel[0], "transmission":
            "Automatik" if re.search(r"automatik|dsg|tronic|steptronic", flat, re.I) else ("Schaltgetriebe" if "schalt" in flat.lower() else ""),
        "co2": None, "mass_kg": None, "euro_norm": None, "owners": None,
        "had_accident": bool(re.search(r"unfallfahrzeug|unfallwagen", flat, re.I)), "damage": [],
        "full_service": None, "non_smoking": None, "hu_until": None,
        "price": num(price.group(1)), "price_net": None, "vat_deductible": "mwst" in flat.lower(),
        "vat_rate": None, "negotiable": None, "market_median_de": None, "price_category": None, "eval_ranges": [],
        "seller_type": "private" if re.search(r"\bprivat", flat, re.I) else "dealer",
        "seller_name": None, "seller_phone": None,
        "city": (re.search(r"\b(\d{5})\s+([A-ZÄÖÜ][\wäöüß\.\- ]{2,30})", flat) or [None, None, None])[2],
        "zip": (re.search(r"\b(\d{5})\s+[A-ZÄÖÜ]", flat) or [None, None])[1],
        "lat": None, "lon": None, "description": flat[:1500], "created": None, "status": "Active",
        "images": [], "warranty": None,
    }


def _html_of(msg: email.message.EmailMessage) -> str:
    part = msg.get_body(preferencelist=("html", "plain"))
    return part.get_content() if part else ""


def fetch_alerts(days: int = 2) -> list[dict]:
    user, pwd = os.getenv("MAIL_USER"), os.getenv("MAIL_APP_PASSWORD")
    if not (user and pwd):
        return []
    host = os.getenv("MAIL_IMAP_HOST", "imap.gmail.com")
    done = set(db.kv_get("mobilede_mail_done_v2", []))
    cars: list[dict] = []
    try:
        with imaplib.IMAP4_SSL(host) as M:
            M.login(user, pwd)
            M.select(os.getenv("MAIL_FOLDER", "INBOX"), readonly=True)
            since = (date.today() - timedelta(days=days)).strftime("%d-%b-%Y")
            _, data = M.search(None, f'(FROM "mobile.de" SINCE {since})')
            log.info("IMAP connecté : %s e-mail(s) mobile.de depuis %s", len(data[0].split()), since)
            db.kv_set("mobilede_mail_last", {"ts": time.time(), "emails": len(data[0].split())})
            for num in data[0].split()[-50:]:
                _, raw = M.fetch(num, "(RFC822)")
                msg = email.message_from_bytes(raw[0][1], policy=email.policy.default)
                mid = msg.get("Message-ID", num.decode())
                if mid in done:
                    continue
                body = _html_of(msg)
                found = parse_email(body)
                subj = msg.get("Subject", "")
                log.info("e-mail mobile.de %s : %s annonces", subj[:60], len(found))
                if not found and re.search(r"Fahrzeug|Angebot|Treffer", subj, re.I):
                    log.warning("alerte mobile.de non reconnue (format changé ?)")
                cars += found
                done.add(mid)
    except (imaplib.IMAP4.error, OSError) as e:
        log.warning("IMAP : %s", e)
        db.kv_set("mobilede_mail_error", str(e)[:200])
        return cars
    db.kv_set("mobilede_mail_done_v2", list(done)[-500:])
    db.kv_set("mobilede_mail_error", None)
    return cars
