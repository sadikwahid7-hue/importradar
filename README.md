# ImportRadar : voitures Allemagne → France (100 % gratuit, sans serveur)

Toutes les ~10 minutes, GitHub Actions lance le bot gratuitement. À chaque passage, il :
1. lit les commandes Telegram reçues ;
2. scanne les recherches AutoScout24.de de `config/searches.json` et analyse chaque nouvelle annonce ou baisse de prix ;
3. envoie sur Telegram les affaires qui passent les seuils de `config/settings.json` ;
4. publie le site sur GitHub Pages : `https://<compte>.github.io/<dépôt>/`.

## Ce que calcule le bot pour chaque annonce
- **Malus officiel** : barème de l'année de 1re immatriculation (2015 à 2026), malus masse, décote mensuelle, plafond.
- **Carte grise IDF** : chevaux fiscaux (CO2/45 + (kW/40)^1,6) × 68,95 € en 2026 et 66,95 € en 2027, divisé par 2 au-delà de 10 ans, plus 13,76 € de frais fixes.
- **Frais** : transport selon la distance réelle (plaques export + train + carburant, ou camion), COC, CT, rapport VIN, préparation, revente, imprévus.
- **TVA** : en mode particulier, il paie le TTC, et la TVA FR s'applique si le véhicule est neuf fiscalement. En mode pro, il achète HT avec autoliquidation, et la revente se fait en TVA normale ou en TVA sur marge.
- **Revente** : annonces AutoScout24.fr comparables (même modèle, puissance ±10 %, année ±1, km ±40 %), régression prix ~ km + âge, moins l'écart entre prix affiché et prix encaissé.
- **Négociation** : offre d'ouverture et prix cible, selon la médiane du marché allemand, le temps en ligne et le type de vendeur.
- **Pièges et checklist du memo** : Unfall, Export only, Gewerbe, Motorschaden… Chaque point est marqué OK, Alerte ou À demander, et le message en allemand pour le vendeur est prêt.

## Mise en route (une seule fois)
1. **Dépôt en public** : Settings → General → Danger Zone → Change visibility → Public. Pages et Actions sont alors gratuits et illimités.
2. **Pages** : Settings → Pages → Source : **GitHub Actions**.
3. **Secrets** : Settings → Secrets and variables → Actions → New repository secret.
   - `TELEGRAM_BOT_TOKEN` : le token donné par @BotFather.
   - `TELEGRAM_JOIN_CODE` : un code de ton choix, pour qu'un collègue puisse s'abonner avec `/start <code>`.
4. **Premier passage** : onglet Actions → radar → Run workflow.
5. **Telegram** : envoie `/start` au bot, ou ajoute-le dans un groupe avec ton collègue et tape `/start` dans le groupe. Le premier `/start` est accepté sans code. Les commandes sont lues au passage suivant, donc la réponse arrive en quelques minutes.

## Commandes Telegram
- `/top` : les 5 meilleures affaires
- `/statut` : état du bot
- `/pause` et `/reprendre` : couper ou relancer les alertes
- `/seuil 2000` : changer la marge minimum
- `/analyse <url autoscout24.de>` : analyser une annonce précise
- `/stop` : ne plus recevoir les alertes dans ce chat

## Modifier les recherches et les hypothèses
- Recherches : édite `config/searches.json` sur GitHub (colle une URL de recherche autoscout24.de avec tes filtres).
- Frais, seuils, mode particulier ou pro : édite `config/settings.json`.

## Tester en local
```bash
pip install -r requirements.txt pytest
python -m pytest
python -m app.run_once && python -m http.server -d site   # http://localhost:8000
```

## Limites (honnêtes)
- **Délai** : GitHub lance les tâches planifiées avec quelques minutes de retard, parfois plus aux heures chargées. Compte environ 10 à 20 minutes entre la mise en ligne d'une annonce et l'alerte.
- **Blocage** : AutoScout24 peut bloquer les IP de GitHub. Si la page Recherches affiche des erreurs, ajoute le secret `FIRECRAWL_API_KEY` (offre gratuite limitée) en secours.
- **Désactivation** : GitHub désactive les tâches planifiées d'un dépôt public sans commit depuis 60 jours. Il suffit alors de cliquer sur « Enable workflow » dans Actions.
- **Visibilité** : le site et le dépôt sont publics (non indexés par Google). Les annonces le sont déjà ; ta liste de modèles surveillés le devient.
- **Sources et données** : seul AutoScout24.de est lu automatiquement (mobile.de bloque les robots). Pour mobile.de ou Kleinanzeigen, utilise le Calculateur du site. Le CO2 manque souvent : il est alors estimé et signalé, et se confirme avec le COC. Le barème malus 2015-2016 est approximatif.
- **Revente** : elle est basée sur AutoScout24.fr. Vérifie la cote La Centrale ou Leboncoin avant d'acheter.
