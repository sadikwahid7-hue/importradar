"""Teste depuis GitHub Actions quels sites allemands répondent (statut HTTP, taille, données présentes)."""
import re, httpx
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
H = {"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9", "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
URLS = {
 "mobile.de": "https://suchen.mobile.de/fahrzeuge/search.html?dam=false&isSearchRequest=true&ms=3500%3B20%3B%3B&s=Car&sb=doc&od=down&vc=Car",
 "mobile.de api": "https://m.mobile.de/consumer/api/search/srp/items?page=1&ms=3500%3B20%3B%3B&sb=doc&od=down&vc=Car",
 "kleinanzeigen": "https://www.kleinanzeigen.de/s-autos/bmw/3er/k0c216+autos.marke_s:bmw+autos.model_s:3er",
 "autohero": "https://www.autohero.com/de/search/?brand=bmw",
 "pkw.de": "https://www.pkw.de/gebrauchtwagen/bmw/3er",
 "heycar": "https://hey.car/gebrauchtwagen/bmw/3er",
 "autoscout24": "https://www.autoscout24.de/lst/bmw/3er",
}
for name, url in URLS.items():
    try:
        r = httpx.get(url, headers=H, timeout=30, follow_redirects=True)
        t = r.text
        marks = [m for m in ["__NEXT_DATA__", "__INITIAL_STATE__", "application/ld+json", "Access Denied", "captcha", "Zugriff", "akamai", "ad-listitem", "window.__"] if m.lower() in t.lower()]
        print(f"{name:14} {r.status_code} {len(t):>8} {r.url} {marks}")
    except Exception as e:
        print(f"{name:14} ERR {e}")
