import json, os
from pathlib import Path
os.environ["DB_PATH"] = "/tmp/test_site.db"
os.environ["CONFIG_DIR"] = str(Path(__file__).parent.parent / "config")
Path("/tmp/test_site.db").unlink(missing_ok=True)
from app import db, analyzer, telegram, site
from app.sources import autoscout24 as as24

FX = Path(__file__).parent / "fixtures"


def test_build_site_and_telegram(tmp_path, monkeypatch):
    db.sync_searches()
    assert len(db.q("SELECT * FROM searches")) >= 40  # + recherches auto des modèles gagnants
    car = as24.parse_detail(json.loads((FX / "as24_detail.json").read_text()), "https://www.autoscout24.de/angebote/x")
    comps = as24.parse_comparables(json.loads((FX / "as24_fr_search.json").read_text()))
    car["price"] = 18000  # dans le budget 8 000-20 000 €
    db.upsert_listing(car, analyzer.analyze(car, comps, db.get_settings()), None)
    n = site.build(str(tmp_path / "site"))
    assert n == 1
    for p in ["index.html", "annonces.html", "suivi.html", "data.js", f"deal/{car['id']}.html", "searches.html", "settings.html", "calc.html"]:
        assert (tmp_path / "site" / p).exists()
    assert "Checklist import" in (tmp_path / "site" / "deal" / f"{car['id']}.html").read_text()

    # Telegram : 1er /start = abonné, un inconnu sans code est refusé, avec code accepté
    sent = []
    db.kv_set("telegram_chats", [])  # indépendant de l'ordre des tests
    monkeypatch.setattr(telegram, "TOKEN", "x")
    monkeypatch.setattr(telegram, "JOIN_CODE", "secret")
    monkeypatch.setattr(telegram, "_api", lambda m, **p: sent.append((m, p)) or {"ok": True})
    telegram._handle({"chat": {"id": 1}, "text": "/start"})
    telegram._handle({"chat": {"id": 2}, "text": "/start"})
    telegram._handle({"chat": {"id": 3}, "text": "/start secret"})
    assert telegram.chat_ids() == ["1", "3"]
    telegram._handle({"chat": {"id": 1}, "text": "/seuil 2500"})
    assert db.get_settings().min_profit_eur == 2500
    sent.clear()
    assert telegram.send_deal(db.get_listing(car["id"]))
    assert sum(1 for m, _ in sent if m in ("sendMessage", "sendPhoto")) == 2
    assert len(telegram.deal_text(db.get_listing(car["id"]))) <= 1024


def test_telegram_invite(monkeypatch):
    sent = []
    db.kv_set("telegram_chats", [])  # indépendant de l'ordre des tests
    monkeypatch.setattr(telegram, "TOKEN", "x")
    monkeypatch.setattr(telegram, "JOIN_CODE", "")
    monkeypatch.setattr(telegram, "_api", lambda m, **p: sent.append((m, p)) or {"ok": True})
    db.kv_set("telegram_chats", ["1"])
    telegram._handle({"chat": {"id": 9}, "text": "/start"})
    assert "9" not in telegram.chat_ids()
    telegram._handle({"chat": {"id": 1}, "text": "/inviter"})
    code = db.kv_get("telegram_invites")[-1]
    telegram._handle({"chat": {"id": 9}, "text": f"/start {code.lower()}"})
    assert "9" in telegram.chat_ids()
    telegram._handle({"chat": {"id": 8}, "text": f"/start {code}"})  # usage unique
    assert "8" not in telegram.chat_ids()
