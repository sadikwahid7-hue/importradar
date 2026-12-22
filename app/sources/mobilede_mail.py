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
         ("diesel", "diesel", "d"), ("benzin", "petrol", "b"), ("autogas", "lpg", "l"), ("erdgas", "cng", "c")]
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


def parse_email(html_body: str) -> list[dict]:
    """Une alerte peut contenir plusieurs annonces : on découpe le HTML entre deux liens d'annonce."""
    links = [(m.start(), m.end(), listing_id(m.group(1)), _text(m.group(2)).strip()) for m in LINK_RE.finditer(html_body)]
    links = [l for l in links if l[2]]
    out: dict[str, dict] = {}
    starts = []
    for i, (s, e, lid, txt) in enumerate(links):
        if lid not in out and lid not in [x[1] for x in starts]:
            starts.append((s, lid))
    for i, (s, lid) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else len(html_body)
        block = _text(html_body[s:end])
        title = next((t for (_, _, l, t) in links if l == lid and len(t) > 3 and "€" not in t), "")
        car = parse_block(lid, title, block)
        if car:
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


def _debug_dump(body: str) -> None:
    """Structure d'une alerte non reconnue, sans données perso (adresses masquées, liens sans paramètres)."""
    mask = lambda t: re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "<mail>", t)  # noqa: E731
    for m in list(LINK_RE.finditer(body))[:40]:
        u = urlparse(htmlmod.unescape(m.group(1)))
        keys = ",".join(sorted(parse_qs(u.query).keys()))[:80]
        log.info("MDEBUG lien %s%s ?%s | %s", u.netloc, u.path[:80], keys, mask(_text(m.group(2)).strip())[:60])
    for line in [l.strip() for l in mask(_text(body)).splitlines() if l.strip()][:120]:
        log.info("MDEBUG txt %s", line[:120])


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
                    _debug_dump(body)  # alerte non reconnue : on garde l'e-mail pour le relire après calibrage
                    continue
                cars += found
                done.add(mid)
    except (imaplib.IMAP4.error, OSError) as e:
        log.warning("IMAP : %s", e)
        db.kv_set("mobilede_mail_error", str(e)[:200])
        return cars
    db.kv_set("mobilede_mail_done_v2", list(done)[-500:])
    db.kv_set("mobilede_mail_error", None)
    return cars
