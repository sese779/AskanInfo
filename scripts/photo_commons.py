"""Photo propre à chaque synthèse, choisie par l'agent de rédaction sur Wikimedia Commons.

1. Chercher des candidates (vignettes à regarder avant de choisir) :
     python scripts/photo_commons.py chercher "Cathédrale de Thiès" DOSSIER_VIGNETTES
   -> écrit DOSSIER_VIGNETTES/1.jpg, 2.jpg… et affiche pour chacune : titre, description,
      auteur, licence, page d'origine, et « DÉJÀ UTILISÉE » si une synthèse l'a déjà.
2. Prendre la candidate retenue pour une synthèse :
     python scripts/photo_commons.py prendre "File:Xxx.jpg" 2026-12-11-nom-de-la-synthese
   -> enregistre static/images/auto-2026-12-11-nom-de-la-synthese.jpg (960 px de large,
      sans métadonnées) et affiche les trois lignes à mettre dans l'en-tête de la synthèse :
      photo, credit_photo, source_photo.

Seules les licences qui permettent la réutilisation avec crédit sont proposées
(domaine public, CC0, CC BY, CC BY-SA). Wikimedia limite le nombre de requêtes :
le script les espace et n'insiste pas au-delà de quelques essais.
"""
import io
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import yaml
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
API = "https://commons.wikimedia.org/w/api.php"
USER_AGENT = "AskanInfoBot/1.0 (https://askaninfo.com)"
LICENCES = re.compile(r"^(cc0|public domain|pd\b|cc by(-sa)? [1-4]\.\d)", re.I)
NOM = re.compile(r"^\d{4}-\d{2}-\d{2}-[a-z0-9-]{3,80}$")
PAUSE = 2


def requete(url):
    for essai in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code != 429 or essai == 3 or "robot policy" in str(e.read()[:300]):
                raise
            time.sleep(15 * (essai + 1))   # trop de requêtes : on patiente, sans insister davantage
    raise RuntimeError("inaccessible")


def texte(valeur):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", valeur or "")).strip()


def infos(params):
    params = dict(params, action="query", format="json", prop="imageinfo",
                  iiprop="url|extmetadata|size|mime")
    pages = json.loads(requete(API + "?" + urllib.parse.urlencode(params))).get("query", {}).get("pages", {})
    return sorted(pages.values(), key=lambda p: p.get("index", 99))


def candidate(page):
    """-> dict si l'image est utilisable (licence, format paysage, assez grande), sinon None."""
    info = (page.get("imageinfo") or [{}])[0]
    meta = info.get("extmetadata") or {}
    licence = texte(meta.get("LicenseShortName", {}).get("value"))
    if info.get("mime") != "image/jpeg" or info.get("width", 0) < 900 or info.get("width", 0) <= info.get("height", 0):
        return None
    if not LICENCES.match(licence) or not info.get("thumburl"):
        return None
    return {"titre": page["title"], "auteur": texte(meta.get("Artist", {}).get("value"))[:100] or "auteur inconnu",
            "licence": licence, "page": info.get("descriptionurl", ""),
            "description": texte(meta.get("ImageDescription", {}).get("value"))[:200],
            "date": texte(meta.get("DateTimeOriginal", {}).get("value"))[:20],
            "image": info["thumburl"].replace("//thumb.wikimedia.org/", "//upload.wikimedia.org/")}


def telecharger(url, tailles):
    """Wikimedia ne sert aux robots que des tailles de vignette standard
    (https://w.wiki/GHai) : on essaie les tailles données, dans l'ordre."""
    erreur = None
    for taille in tailles:
        try:
            return requete(re.sub(r"/\d+px-", f"/{taille}px-", url, count=1)), None
        except Exception as e:
            erreur = e
            time.sleep(PAUSE)
    return None, erreur


def deja_utilisees():
    """Pages d'origine des photos déjà prises par une synthèse."""
    pages = set()
    for f in (ROOT / "content" / "syntheses").glob("*.md"):
        m = re.match(r"^---\n(.*?)\n---\n", f.read_text(encoding="utf-8"), re.S)
        if m:
            src = (yaml.safe_load(m.group(1)) or {}).get("source_photo")
            if src:
                pages.add(str(src).strip())
    return pages


def chercher(recherche, dossier, n=6):
    dossier = Path(dossier)
    dossier.mkdir(parents=True, exist_ok=True)
    pages = infos({"generator": "search", "gsrnamespace": 6, "gsrsearch": f"{recherche} filetype:bitmap",
                   "gsrlimit": 20, "iiurlwidth": 330})
    utilisees = deja_utilisees()
    trouvees = [c for c in map(candidate, pages) if c][:n]
    for k, c in enumerate(trouvees, 1):
        time.sleep(PAUSE)
        vignette, erreur = telecharger(c["image"], ("330", "500", "960"))
        if vignette:
            image = Image.open(io.BytesIO(vignette)).convert("RGB")
            image.thumbnail((500, 500))
            image.save(dossier / f"{k}.jpg", "JPEG", quality=80)
        else:
            print(f"{k}. (vignette indisponible : {erreur})")
        marque = "  DÉJÀ UTILISÉE" if c["page"] in utilisees else ""
        print(f"{k}. {c['titre']}{marque}\n   {c['description']}\n   {c['auteur']} | {c['licence']} | {c['date']}\n   {c['page']}")
    if not trouvees:
        print("Aucune photo libre utilisable pour cette recherche.")


def prendre(titre, slug):
    if not NOM.fullmatch(slug):
        sys.exit("nom de synthèse invalide (AAAA-MM-JJ-nom-court)")
    if not titre.startswith("File:"):
        titre = "File:" + titre
    pages = infos({"titles": titre, "iiurlwidth": 960})
    c = candidate(pages[0]) if pages else None
    if not c:
        sys.exit("photo introuvable ou licence non utilisable")
    if c["page"] in deja_utilisees():
        sys.exit("photo déjà utilisée par une autre synthèse : choisis-en une autre")
    donnees, erreur = telecharger(c["image"], ("960", "500"))
    if not donnees:
        sys.exit(f"téléchargement impossible ({erreur}) : réessaie plus tard ou passe à la synthèse suivante")
    image = Image.open(io.BytesIO(donnees)).convert("RGB")
    sortie = ROOT / "static" / "images" / f"auto-{slug}.jpg"
    image.save(sortie, "JPEG", quality=80, optimize=True)   # réenregistrée : aucune métadonnée conservée
    credit = f"Photo : {c['auteur']}, {c['licence']}, via Wikimedia Commons".replace('"', "'")
    print(f'photo: /static/images/auto-{slug}.jpg\ncredit_photo: "{credit}"\nsource_photo: {c["page"]}')


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "chercher":
        chercher(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 4 and sys.argv[1] == "prendre":
        prendre(sys.argv[2], sys.argv[3])
    else:
        sys.exit(__doc__)
