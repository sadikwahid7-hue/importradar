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


def _pub(car: dict) -> str:
    from datetime import datetime, timezone
    try:
        t = datetime.fromisoformat(car["created"].replace("Z", "+00:00")) if car.get("created") else None
    except ValueError:
        t = None
    if not t:
        return ""
    m = int((datetime.now(timezone.utc) - t).total_seconds() // 60)
    when = f"{m} min" if m < 60 else (f"{m // 60} h" if m < 2880 else f"{m // 1440} j")
    return ("🔥 Publiée il y a " if m < 180 else "🕒 Publiée il y a ") + when + "\n"


def _src(car: dict) -> str:
    src = car.get("source") or ""
    name = "AutoScout24" if "autoscout" in src else ("Kleinanzeigen" if "klein" in src else "mobile.de")
    return name + {"NL": " 🇳🇱 Pays-Bas", "BE": " 🇧🇪 Belgique", "AT": " 🇦🇹 Autriche"}.get(car.get("country"), " 🇩🇪")


def deal_text(row: dict) -> str:
    """Fiche compacte (≤ 1 024 caractères pour tenir sous la photo)."""
    from .analyzer import verdict
    car, a = row["car"], row["analysis"]
    c, n = a["costs"], a["negotiation"]
    v = verdict(c["profit"], c["roi_pct"], a.get("confidence"))
    e = html.escape
    hist = row.get("price_history") or []
    drop = ""
    if len(hist) >= 2 and hist[-1][1] and hist[-2][1] and hist[-1][1] < hist[-2][1]:
        drop = f"📉 Baisse de prix : {eur(hist[-2][1])} → {eur(hist[-1][1])}\n"
    reg = car.get("first_reg") or ""
    fees = c["total_cost"] - c["purchase_price"]
    flags = "".join(f"⚠️ {e(f)}\n" for f in a["red_flags"][:2])
    phone = next((p["label"] for p in car.get("seller_phones") or [] if p.get("label")), None)
    return (
        f"{v['emoji']} <b>{v['label'].upper()}</b>\n"
        f"<b>{e(car['title'][:70])}</b>\n"
        f"💶 Prix <b>{eur(car['price'])}</b> · 💰 Bénéfice net <b>{'+' if c['profit'] > 0 else ''}{eur(c['profit'])}</b> ({c['roi_pct']} %)\n"
        f"{drop}"
        f"{_pub(car)}"
        f"📅 {reg[5:7]}/{reg[:4]} · 🛣 {int(car.get('km') or 0):,} km".replace(",", " ")
        + (f" · {car['hp']} ch" if car.get("hp") else "") + f" · {e(car.get('fuel_label') or '')}\n"
        + (f"🔥 <b>Modèle qui se revend bien en France</b>{(' · ' + e(a['hot'])) if isinstance(a.get('hot'), str) else ''}\n" if a.get("hot") else "")
        + f"🧮 Revente 🇫🇷 {eur(c['resale_price'])} − achat − frais {eur(fees)}\n"
        f"🧾 Dont malus {eur(c['malus'])}, carte grise {eur(c['carte_grise'])}, transport {eur(c['transport'])}\n"
        f"🤝 Négo : viser {eur(n['target'])} → bénéfice {eur(a['profit_after_nego'])}\n"
        f"📍 {e(car.get('city') or '?')} ({c['distance_km']} km) · {'Pro' if car.get('seller_type') == 'dealer' else 'Particulier'} · {_src(car)}\n"
        + (f"📞 {e(phone)}\n" if phone else "")
        + flags
    )[:1024]


def send_deal(row: dict, to: list[str] | None = None) -> bool:
    cids = to or chat_ids()
    if not (TOKEN and cids):
        return False
    car = row["car"]
    btns = [[{"text": f"Voir l'annonce ({_src(car)})", "url": car["url"]}]]
    row2 = []
    if deal_link(car["id"]):
        row2.append({"text": "📋 Fiche complète", "url": deal_link(car["id"])})
    if car.get("whatsapp"):
        row2.append({"text": "💬 WhatsApp", "url": f"https://wa.me/{car['whatsapp']}"})
    if row2:
        btns.append(row2)
    fr = ((row.get("analysis") or {}).get("resale") or {}).get("closest") or []
    if fr:  # la même voiture en vente en France : preuve du prix de revente en un clic
        btns.insert(1, [{"text": f"🇫🇷 En vente en France : {eur(x['price'])}", "url": x["url"]} for x in fr[:2]])
    text = deal_text(row)
    ok = False
    for cid in cids:
        res = None
        if car.get("images"):
            res = _api("sendPhoto", chat_id=cid, photo=car["images"][0], caption=text, parse_mode="HTML",
                       reply_markup={"inline_keyboard": btns})
        if not (res and res.get("ok")):  # pas de photo ou photo refusée
            res = _api("sendMessage", chat_id=cid, text=text, parse_mode="HTML", disable_web_page_preview=True,
                       reply_markup={"inline_keyboard": btns})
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
        invites = db.kv_get("telegram_invites", [])
        ok_invite = arg.strip() and arg.strip().upper() in invites
        if ok_invite:
            db.kv_set("telegram_invites", [c for c in invites if c != arg.strip().upper()])  # code à usage unique
        if not chats or ok_invite or (JOIN_CODE and arg.strip() == JOIN_CODE):
            db.kv_set("telegram_chats", db.kv_get("telegram_chats", []) + [cid])
            send("✅ Abonné aux alertes ImportRadar. Voici les 3 meilleures affaires du moment. /aide pour les commandes.", me)
            for r in db.list_listings("profit", 3):
                send_deal(r, me)
        else:
            send("Accès refusé. Envoie /start suivi du code d'accès.", me)
        return
    if cid not in chats:
        return  # on ignore les inconnus
    if cmd == "/inviter":
        import secrets as _secrets
        code = _secrets.token_hex(3).upper()
        db.kv_set("telegram_invites", (db.kv_get("telegram_invites", []) + [code])[-10:])
        send(f"Code d'invitation (une seule utilisation). Ton associé ouvre le bot et envoie :\n/start {code}", me)
        return
    if cmd in ("/aide", "/help", "/start"):
        send("/inviter : code pour ajouter un associé\n/top : 5 meilleures affaires\n/statut : état du bot\n/pause · /reprendre : alertes\n"
             "/seuil 2000 : marge mini pour alerter\n/analyse URL : analyser une annonce AutoScout24 ou Kleinanzeigen\n"
             "/stop : ne plus recevoir les alertes ici\n(réponse sous quelques minutes)", me)
    elif cmd == "/stop":
        db.kv_set("telegram_chats", [c for c in db.kv_get("telegram_chats", []) if c != cid])
        send("Désabonné.", me)
    elif cmd == "/top":
        rows = db.list_listings("profit", 5)
        if not rows:
            send("Aucune annonce analysée pour l'instant.", me)
        for r in rows:
            send_deal(r, me)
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
