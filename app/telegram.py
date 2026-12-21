"""Bot Telegram : alertes vers un ou plusieurs chats (perso ou groupe) + commandes.

Pas de serveur : les commandes sont lues à chaque passage de la tâche planifiée (délai de quelques minutes)."""
from __future__ import annotations

import html
import logging
import os
import threading
import time

import httpx

from . import db

log = logging.getLogger("telegram")
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
BASE_URL = os.getenv("BASE_URL", "").rstrip("/")
JOIN_CODE = os.getenv("TELEGRAM_JOIN_CODE", "")


def _api(method: str, **payload):
    if not TOKEN:
        return None
    try:
        r = httpx.post(f"https://api.telegram.org/bot{TOKEN}/{method}", json=payload, timeout=40)
        data = r.json()
        if not data.get("ok"):
            log.warning("telegram %s: %s", method, data)
        return data
    except httpx.HTTPError as e:
        log.warning("telegram %s: %s", method, e)
        return None


def chat_ids() -> list[str]:
    env = [c.strip() for c in os.getenv("TELEGRAM_CHAT_IDS", "").split(",") if c.strip()]
    return list(dict.fromkeys(env + db.kv_get("telegram_chats", [])))


def deal_link(lid: str) -> str:
    return f"{BASE_URL}/deal/{lid}.html" if BASE_URL else ""


def eur(v) -> str:
    return f"{int(round(v or 0)):,} €".replace(",", " ")


def deal_text(row: dict) -> str:
    car, a = row["car"], row["analysis"]
    c, n, r = a["costs"], a["negotiation"], a["resale"]
    e = html.escape
    hist = row.get("price_history") or []
    drop = ""
    if len(hist) >= 2 and hist[-1][1] and hist[-2][1] and hist[-1][1] < hist[-2][1]:
        drop = f"📉 <b>Baisse de prix</b> : {eur(hist[-2][1])} → {eur(hist[-1][1])}\n"
    flags = "".join(f"⚠️ {e(f)}\n" for f in a["red_flags"][:4])
    asks = [i["label"] for i in a["checklist"] if i["status"] == "ask"][:5]
    return (
        f"🚗 <b>{e(car['title'][:80])}</b>\n"
        f"{drop}"
        f"{car['first_reg'][:7]} · {int(car.get('km') or 0):,} km · {car.get('hp') or '?'} ch · "
        f"{e(car.get('fuel_label') or '')} · {e(car.get('transmission') or '')}\n"
        f"📍 {e(car.get('city') or '?')} ({c['distance_km']} km) · {'Pro' if car['seller_type'] == 'dealer' else 'Particulier'}"
        f" · en ligne depuis {a['days_online'] if a['days_online'] is not None else '?'} j\n\n"
        f"💶 <b>Achat</b> : {eur(car['price'])}" + (f" (HT {eur(car['price_net'])})" if car.get("price_net") else "") + "\n"
        f"🤝 <b>Négo</b> : ouvrir à {eur(n['opening'])}, viser {eur(n['target'])} (-{n['pct']} %)\n"
        f"🇫🇷 <b>Revente estimée</b> : {eur(c['resale_price'])} ({r.get('n', 0)} annonces FR, {e(r.get('method', ''))})\n\n"
        f"<b>Frais</b> : transport {eur(c['transport'])} · carte grise {eur(c['carte_grise'])} · malus {eur(c['malus'])}"
        f" · COC {eur(c['coc'])} · CT {eur(c['ct'])} · prépa {eur(c['prep'])} · imprévus {eur(c['contingency'])}"
        + (f" · TVA {eur(c['vat_to_pay'])}" if c["vat_to_pay"] else "") + "\n"
        f"<b>Coût total</b> : {eur(c['total_cost'])}\n\n"
        f"✅ <b>Marge nette : {eur(c['profit'])}</b> ({c['roi_pct']} %) · après négo : {eur(a['profit_after_nego'])}\n"
        f"🎯 Score {a['score']}/100 · confiance {a['confidence']}/100\n"
        f"{flags}"
        + (f"\n❓ À demander : {e(', '.join(asks))}" if asks else "")
    )


def send_deal(row: dict, to: list[str] | None = None) -> bool:
    cids = to or chat_ids()
    if not (TOKEN and cids):
        return False
    car = row["car"]
    btns = [{"text": "Annonce", "url": car["url"]}]
    if deal_link(car["id"]):
        btns.append({"text": "Fiche complète", "url": deal_link(car["id"])})
    ok = False
    for cid in cids:
        if car.get("images"):
            _api("sendPhoto", chat_id=cid, photo=car["images"][0])
        res = _api("sendMessage", chat_id=cid, text=deal_text(row)[:4000], parse_mode="HTML",
                   disable_web_page_preview=True, reply_markup={"inline_keyboard": [btns]})
        ok = ok or bool(res and res.get("ok"))
    return ok


def send(text: str, to: list[str] | None = None) -> None:
    for cid in (to or chat_ids()):
        if TOKEN:
            _api("sendMessage", chat_id=cid, text=text[:4000], parse_mode="HTML", disable_web_page_preview=True)


def _handle(msg: dict) -> None:
    from . import scanner  # import local (évite le cycle)
    cid = str(msg["chat"]["id"])
    me = [cid]
    chats = chat_ids()
    text = (msg.get("text") or "").strip()
    cmd, _, arg = text.partition(" ")
    cmd = cmd.split("@")[0]  # /top@MonBot dans un groupe
    if cmd == "/start" and cid not in chats:
        if not chats or (JOIN_CODE and arg.strip() == JOIN_CODE):
            db.kv_set("telegram_chats", db.kv_get("telegram_chats", []) + [cid])
            send("✅ Abonné aux alertes ImportRadar. /aide pour les commandes.", me)
        else:
            send("Accès refusé. Envoie /start suivi du code d'accès.", me)
        return
    if cid not in chats:
        return  # on ignore les inconnus
    if cmd in ("/aide", "/help", "/start"):
        send("/top : 5 meilleures affaires\n/statut : état du bot\n/pause · /reprendre : alertes\n"
             "/seuil 2000 : marge mini pour alerter\n/analyse URL : analyser une annonce AutoScout24 ou Kleinanzeigen\n"
             "/stop : ne plus recevoir les alertes ici\n(réponse sous quelques minutes)", me)
    elif cmd == "/stop":
        db.kv_set("telegram_chats", [c for c in db.kv_get("telegram_chats", []) if c != cid])
        send("Désabonné.", me)
    elif cmd == "/top":
        rows = db.list_listings("score", 5)
        if not rows:
            send("Aucune annonce analysée pour l'instant.", me)
        for r in rows:
            send(f"<b>{html.escape(r['title'][:70])}</b>\nMarge {eur(r['profit'])} ({r['roi']} %) · score {r['score']}\n"
                 f"{deal_link(r['id']) or r['url']}", me)
    elif cmd == "/pause":
        db.kv_set("paused", True)
        send("⏸ Alertes en pause.")
    elif cmd == "/reprendre":
        db.kv_set("paused", False)
        send("▶️ Alertes réactivées.")
    elif cmd == "/seuil" and arg.strip().isdigit():
        db.save_override(min_profit_eur=float(arg))
        send(f"Seuil de marge réglé à {eur(float(arg))}.")
    elif cmd == "/statut":
        last = db.kv_get("last_scan")
        n = db.q("SELECT COUNT(*) c FROM listings")[0]["c"]
        send(f"Dernier scan : {time.strftime('%d/%m %H:%M', time.gmtime(last)) + ' UTC' if last else 'jamais'}\n"
             f"Annonces analysées : {n}\nAlertes : {'en pause' if db.kv_get('paused', False) else 'actives'}\n"
             f"Seuil : {eur(db.get_settings().min_profit_eur)}", me)
    elif cmd == "/analyse" and ("autoscout24" in arg or "kleinanzeigen.de" in arg):
        row = scanner.process_url(arg.strip(), notify=False)
        if row:
            send_deal(row, me)
        else:
            send("Impossible de lire cette annonce.", me)


def poll_once() -> int:
    """Lit et traite les messages reçus depuis le dernier passage."""
    if not TOKEN:
        return 0
    offset = db.kv_get("tg_offset", 0)
    if not db.kv_get("tg_me_logged"):
        me = (_api("getMe") or {}).get("result") or {}
        log.info("bot Telegram : @%s", me.get("username"))
    data = _api("getUpdates", offset=offset, timeout=0)
    log.info("telegram : %s message(s) reçu(s), %s abonné(s)", len((data or {}).get("result", [])), len(chat_ids()))
    n = 0
    for u in (data or {}).get("result", []):
        offset = u["update_id"] + 1
        db.kv_set("tg_offset", offset)
        m = u.get("message") or u.get("channel_post")
        if m:
            n += 1
            try:
                _handle(m)
            except Exception:  # noqa: BLE001
                log.exception("commande telegram")
    return n
