"""Teste depuis GitHub Actions des URLs de recherche (statut, nb d'annonces, titre)."""
import re, sys, httpx
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
H = {"User-Agent": UA, "Accept-Language": "de-DE,de;q=0.9", "Accept": "text/html,application/xhtml+xml,*/*;q=0.8"}
for url in open(sys.argv[1]).read().split():
    try:
        r = httpx.get(url, headers=H, timeout=30, follow_redirects=True)
        h1 = re.search(r"<h1[^>]*>(.*?)</h1>", r.text, re.S)
        n = r.text.count("data-adid=") or r.text.count('"id":')
        print(r.status_code, n, re.sub(r"<[^>]+>|\s+", " ", h1.group(1)).strip()[:90] if h1 else "-", "|", str(r.url)[:160])
    except Exception as e:
        print("ERR", e, url)
