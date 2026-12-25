"""Stockage SQLite (un seul fichier, zéro maintenance)."""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from dataclasses import fields

from .costs import Settings

DB_PATH = os.getenv("DB_PATH", "data/autoimport.db")
_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS searches (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, url TEXT NOT NULL, active INTEGER DEFAULT 1,
  last_run REAL, last_count INTEGER DEFAULT 0, last_error TEXT);
CREATE TABLE IF NOT EXISTS listings (
  id TEXT PRIMARY KEY, source TEXT, url TEXT, title TEXT, price REAL, km REAL, first_reg TEXT,
  car TEXT, analysis TEXT, profit REAL, roi REAL, score INTEGER, confidence INTEGER,
  first_seen REAL, last_seen REAL, price_history TEXT DEFAULT '[]', status TEXT DEFAULT 'new',
  alerted INTEGER DEFAULT 0, search_id INTEGER);
CREATE INDEX IF NOT EXISTS ix_listings_score ON listings(score DESC);
CREATE TABLE IF NOT EXISTS seen (id TEXT PRIMARY KEY, price REAL, ts REAL);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS comps_cache (k TEXT PRIMARY KEY, v TEXT, ts REAL);
"""



def conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


_c: sqlite3.Connection | None = None


def db() -> sqlite3.Connection:
    global _c
    if _c is None:
        _c = conn()
        _c.executescript(SCHEMA)
        _c.commit()
    return _c


def q(sql: str, args=()) -> list[sqlite3.Row]:
    with _lock:
        return db().execute(sql, args).fetchall()


def x(sql: str, args=()) -> None:
    with _lock:
        db().execute(sql, args)
        db().commit()


# ---------- réglages
CONFIG_DIR = os.getenv("CONFIG_DIR", "config")


def _apply(s: Settings, data: dict) -> None:
    for f in fields(Settings):
        if f.name in data:
            setattr(s, f.name, type(getattr(s, f.name))(data[f.name]))


def get_settings() -> Settings:
    """config/settings.json (modifiable sur GitHub) puis surcharges faites via Telegram (/seuil)."""
    s = Settings()
    path = os.path.join(CONFIG_DIR, "settings.json")
    if os.path.exists(path):
        _apply(s, json.load(open(path, encoding="utf-8")))
    row = q("SELECT v FROM kv WHERE k='settings'")
    if row:
        _apply(s, json.loads(row[0]["v"]))
    return s


def sync_searches() -> None:
    """Aligne la table des recherches sur config/searches.json."""
    path = os.path.join(CONFIG_DIR, "searches.json")
    if not os.path.exists(path):
        return
    wanted = json.load(open(path, encoding="utf-8"))
    from . import market  # + recherches automatiques des modèles gagnants (étude de marché DE→FR)
    st = get_settings()
    wanted += market.hunt_searches(st.hot_min_purchase_eur, st.max_purchase_eur)
    urls = {w["url"] for w in wanted}
    for r in q("SELECT id, url FROM searches"):
        if r["url"] not in urls:
            x("DELETE FROM searches WHERE id=?", (r["id"],))
    for w in wanted:
        if q("SELECT 1 FROM searches WHERE url=?", (w["url"],)):
            x("UPDATE searches SET name=?, active=? WHERE url=?", (w["name"], int(w.get("active", True)), w["url"]))
        else:
            x("INSERT INTO searches(name,url,active) VALUES(?,?,?)", (w["name"], w["url"], int(w.get("active", True))))


def save_override(**kw) -> None:
    row = q("SELECT v FROM kv WHERE k='settings'")
    data = json.loads(row[0]["v"]) if row else {}
    data.update(kw)
    x("INSERT OR REPLACE INTO kv(k,v) VALUES('settings',?)", (json.dumps(data),))


def prune(days: int = 45) -> None:
    """Garde la base légère : supprime les annonces vues il y a plus de N jours."""
    lim = time.time() - days * 86400
    x("DELETE FROM listings WHERE last_seen < ? AND status != 'favorite'", (lim,))
    x("DELETE FROM seen WHERE ts < ?", (lim,))
    x("DELETE FROM comps_cache WHERE ts < ?", (time.time() - 3 * 86400,))


def kv_get(k: str, default=None):
    row = q("SELECT v FROM kv WHERE k=?", (k,))
    return json.loads(row[0]["v"]) if row else default


def kv_set(k: str, v) -> None:
    x("INSERT OR REPLACE INTO kv(k,v) VALUES(?,?)", (k, json.dumps(v)))


# ---------- annonces
def seen_price(listing_id: str) -> float | None:
    row = q("SELECT price FROM seen WHERE id=?", (listing_id,))
    return row[0]["price"] if row else None


def mark_seen(listing_id: str, price: float | None) -> None:
    x("INSERT OR REPLACE INTO seen(id,price,ts) VALUES(?,?,?)", (listing_id, price, time.time()))


def upsert_listing(car: dict, analysis: dict, search_id: int | None) -> None:
    now = time.time()
    old = q("SELECT price, price_history, first_seen, status, alerted FROM listings WHERE id=?", (car["id"],))
    hist = json.loads(old[0]["price_history"]) if old else []
    if not hist or hist[-1][1] != car.get("price"):
        hist.append([now, car.get("price")])
    c = analysis["costs"]
    x("""INSERT OR REPLACE INTO listings(id,source,url,title,price,km,first_reg,car,analysis,profit,roi,score,confidence,
         first_seen,last_seen,price_history,status,alerted,search_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
      (car["id"], car["source"], car["url"], car["title"], car.get("price"), car.get("km"), car.get("first_reg"),
       json.dumps(car, ensure_ascii=False), json.dumps(analysis, ensure_ascii=False), c["profit"], c["roi_pct"],
       analysis["score"], analysis["confidence"], old[0]["first_seen"] if old else now, now, json.dumps(hist),
       old[0]["status"] if old else "new", old[0]["alerted"] if old else 0, search_id))


def get_listing(listing_id: str) -> dict | None:
    rows = q("SELECT * FROM listings WHERE id=?", (listing_id,))
    return _row(rows[0]) if rows else None


def refresh_analyses() -> int:
    """Recalcule frais et bénéfice de toutes les annonces gardées (barèmes, décote du mois, réglages)
    à partir de l'estimation de revente déjà faite : pas d'accès réseau, ne touche ni l'historique ni les dates."""
    from . import analyzer
    s = get_settings()
    n = 0
    for r in q("SELECT id, car, analysis FROM listings"):
        car, old = json.loads(r["car"]), json.loads(r["analysis"])
        if not old.get("resale"):
            continue
        a = analyzer.analyze_with_resale(car, old["resale"], s)
        c = a["costs"]
        x("UPDATE listings SET analysis=?, profit=?, roi=?, score=?, confidence=? WHERE id=?",
          (json.dumps(a, ensure_ascii=False), c["profit"], c["roi_pct"], a["score"], a["confidence"], r["id"]))
        n += 1
    return n


def _row(r: sqlite3.Row) -> dict:
    d = dict(r)
    d["car"] = json.loads(d["car"])
    d["analysis"] = json.loads(d["analysis"])
    d["price_history"] = json.loads(d["price_history"] or "[]")
    return d


def list_listings(order: str = "score", limit: int = 200, min_profit: float | None = None,
                  status: str | None = None) -> list[dict]:
    col = {"score": "score DESC", "profit": "profit DESC", "roi": "roi DESC", "recent": "first_seen DESC",
           "price": "price ASC"}.get(order, "score DESC")
    where, args = ["status != 'hidden'"], []
    if get_settings().dealers_only:  # garages pros uniquement (site, /top, nouvel abonné)
        where.append("COALESCE(json_extract(car, '$.seller_type'), '') != 'private'")
    if status:
        where = ["status = ?"]
        args.append(status)
    if min_profit is not None:
        where.append("profit >= ?")
        args.append(min_profit)
    rows = q(f"SELECT * FROM listings WHERE {' AND '.join(where)} ORDER BY {col} LIMIT ?", (*args, limit))
    return [_row(r) for r in rows]


def comps_get(key: str, max_age_s: float = 86400):
    row = q("SELECT v, ts FROM comps_cache WHERE k=?", (key,))
    if row and time.time() - row[0]["ts"] < max_age_s:
        return json.loads(row[0]["v"])
    return None


def comps_set(key: str, v) -> None:
    x("INSERT OR REPLACE INTO comps_cache(k,v,ts) VALUES(?,?,?)", (key, json.dumps(v), time.time()))
