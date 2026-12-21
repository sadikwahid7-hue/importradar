"""Un passage complet (lancé par GitHub Actions toutes les ~10 min) :
commandes Telegram -> scan des recherches -> alertes -> génération du site statique."""
from __future__ import annotations

import logging
import os

from . import db, scanner, site, telegram

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("run")


def main() -> None:
    db.db()
    db.sync_searches()
    telegram.poll_once()
    n = scanner.scan_once(budget_s=float(os.getenv("SCAN_BUDGET_S", "420")))
    telegram.poll_once()  # commandes arrivées pendant le scan
    db.prune()
    log.info("analyses recalculées : %s", db.refresh_analyses())
    pages = site.build(os.getenv("SITE_DIR", "site"))
    log.info("passage terminé : %s annonces analysées, %s fiches publiées", n, pages)


if __name__ == "__main__":
    main()
