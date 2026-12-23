"""Construit le site statique dans _site/ à partir de :
- data/items.json        (fil d'actualité : titres + liens vers les sources)
- content/articles/*.md  (vos articles, signés « Rédaction »)
- content/syntheses/*.md (synthèses écrites par l'agent)
"""

import json
import os
import re
import shutil
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

import markdown
import nh3
import yaml
from jinja2 import Environment, FileSystemLoader

from check_overlap import passages_copies
from images_partage import image_article, image_site
from images_web import preparer as preparer_photo
from pwa import PAGES_HORS_LIGNE, ecrire_pwa
from regroupement import illustration, image_media, image_pour, lire_images, sujets

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"
NOM_SITE = "AskanInfo"
CONTACT = "contact@askaninfo.com"
# Adresse publique du site (à changer si vous prenez un nom de domaine)
URL_SITE = os.environ.get("URL_SITE", "https://askaninfo.com").rstrip("/")
DESCRIPTION = "Le Sénégal, l'Afrique, le monde : l'actualité en un seul endroit. Toute l'actualité du Sénégal et des Sénégalais, avec les sources."

# Balises HTML autorisées dans les articles (tout le reste, dont <script>, est supprimé)
BALISES = {"p", "br", "hr", "h2", "h3", "h4", "strong", "em", "b", "i", "u", "a", "ul", "ol",
           "li", "blockquote", "code", "pre", "img", "figure", "figcaption", "table",
           "thead", "tbody", "tr", "th", "td", "sup", "sub"}
ATTRIBUTS = {"a": {"href", "title"}, "img": {"src", "alt", "title", "width", "height"},
             "th": {"align"}, "td": {"align"}, "sup": {"id"}, "li": {"id"}}
# Les vidéos YouTube intégrées sont permises dans vos articles, pas dans les synthèses
BALISES_REDACTION = BALISES | {"iframe"}
ATTRIBUTS_REDACTION = ATTRIBUTS | {"iframe": {"src", "width", "height", "title", "allowfullscreen"}}
# titres sur la migration (pour séparer, en Diaspora, la vie à l'étranger des départs en mer)
MIGRATION = re.compile(r"migr|pirogue|naufrag|clandestin|passeur|canaries|chavir|secouru|candidats? au départ|"
                       r"lompoul|émigration irrégulière|emigration irreguliere|traversée|en mer\b|la mer\b|routes? du désespoir|dnlt|trafic de migrants", re.I)
def motif_joueurs():
    """Titres qui parlent d'un joueur sénégalais (joueurs.yaml), ou d'un « Sénégalais »
    dans un championnat étranger."""
    f = ROOT / "joueurs.yaml"
    j = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    def sans_accent(t):
        return "".join(c for c in unicodedata.normalize("NFD", str(t).lower()) if unicodedata.category(c) != "Mn")
    noms = [re.escape(sans_accent(n).strip()) for n in j.get("joueurs") or [] if str(n).strip()]
    comp = [re.escape(sans_accent(n).strip()) for n in j.get("competitions") or [] if str(n).strip()]
    joueur = re.compile(r"\b(?:" + "|".join(noms) + r")\b") if noms else None
    championnat = re.compile(r"\b(?:" + "|".join(comp) + r")\b") if comp else None
    senegalais = re.compile(r"\bsenegalais(?:e|es)?\b")

    # sujets de l'équipe nationale : restent dans « Équipes nationales et sport au Sénégal »
    selection = re.compile(r"vieira|selection|equipe nationale|taniere|eliminatoire|\bcan\b|lions de la teranga|"
                           r"leopold sedar senghor|diamniadio|forfait|convoqu|liste des")

    # titre politique (« le député Mamadou Mory Diaw ») : jamais dans les Lions à l'étranger
    politique = re.compile(r"assemblee|\bdepute|dissolution|budget|loi de finances|\bpastef\b|kii?raa?y|"
                           r"takku wallu|ministre|gouvernement|\bparti\b")

    def test(titre):
        t = sans_accent(titre)
        if selection.search(t) or politique.search(t):
            return False
        return bool((joueur and joueur.search(t)) or
                    (championnat and championnat.search(t) and senegalais.search(t)))
    return test


def motif_lutte():
    """Titres qui parlent de lutte sénégalaise (mots de l'arène ou lutteur de joueurs.yaml).
    « lutte contre / anti / pour » (corruption, paludisme…) n'en fait pas partie."""
    f = ROOT / "joueurs.yaml"
    j = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}) if f.exists() else {}
    def sans_accent(t):
        return "".join(c for c in unicodedata.normalize("NFD", str(t).lower()) if unicodedata.category(c) != "Mn")
    noms = [re.escape(sans_accent(n).strip()) for n in j.get("lutteurs") or [] if str(n).strip()]
    motif = re.compile(r"\b(?:lutte(?!\s+(?:contre|anti|pour|de\s+classes?|independant|arme|syndical|politique))|lutteurs?|lamb|arene nationale|"
                       r"open[- ]press|\bcng\b|ecurie|combat royal"
                       + ("|" + "|".join(noms) if noms else "") + r")\b")
    return lambda titre: bool(motif.search(sans_accent(titre)))


MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet",
        "août", "septembre", "octobre", "novembre", "décembre"]


def lien_valide(url):
    return isinstance(url, str) and re.match(r"^https?://[^\s\"'<>]+$", url.strip()) is not None


def nettoyer_html(html, type_):
    if type_ == "article":
        propre = nh3.clean(html, tags=BALISES_REDACTION, attributes=ATTRIBUTS_REDACTION,
                           url_schemes={"http", "https", "mailto"}, link_rel="noopener")
        # iframes : seulement YouTube
        return re.sub(r'<iframe(?![^>]*src="https://www\.youtube(-nocookie)?\.com/embed/)[^>]*>.*?</iframe>',
                      "", propre, flags=re.S)
    return nh3.clean(html, tags=BALISES, attributes=ATTRIBUTS,
                     url_schemes={"http", "https"}, link_rel="noopener")


def slugify(texte):
    t = unicodedata.normalize("NFKD", texte).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")


def parse_date(valeur):
    if isinstance(valeur, datetime):
        d = valeur
    else:
        d = datetime.fromisoformat(str(valeur))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def date_fr(d):
    return f"{d.day} {MOIS[d.month - 1]} {d.year} à {d:%H:%M}"


def lire_contenus(dossier, type_):
    contenus = []
    for f in sorted((ROOT / "content" / dossier).glob("*.md")):
        if f.name.startswith("_"):
            continue
        texte = f.read_text(encoding="utf-8")
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", texte, re.S)
        if not m:
            print(f"  ! {f.name} : en-tête manquant, ignoré")
            continue
        meta = yaml.safe_load(m.group(1)) or {}
        if meta.get("brouillon"):
            continue
        if type_ == "synthese" and passages_copies(f):
            print(f"  ! {f.name} : trop proche des sources, NON publiée (voir check_overlap.py)")
            continue
        date = parse_date(meta.get("date", datetime.fromtimestamp(f.stat().st_mtime, timezone.utc)))
        # photo choisie à la main dans Pages CMS (prioritaire sur les mots-clés)
        photo = None
        if meta.get("photo"):
            photo = illustration(ROOT, meta.get("photo"), meta.get("credit_photo"))
            if not photo:
                print(f"  ! {f.name} : photo ignorée (fichier absent ou crédit manquant) : {meta.get('photo')}")
        contenus.append({
            "photo": photo,
            "type": type_,
            "titre": meta["titre"],
            "chapo": meta.get("chapo", ""),
            "rubrique": meta.get("rubrique", "Actualité"),
            "auteur": meta.get("auteur", "Rédaction" if type_ == "article" else "Synthèse automatique"),
            "sources": [s for s in meta.get("sources") or []
                        if isinstance(s, dict) and lien_valide(s.get("url"))],
            "date": date,
            "date_fr": date_fr(date),
            "slug": f.stem,
            "html": nettoyer_html(markdown.markdown(m.group(2), extensions=["extra"]), type_),
            "texte": m.group(2),
        })
    return contenus


def audio_article(slug):
    """Version audio d'une synthèse (data/audio/<slug>.json), servie depuis le site si possible."""
    f = ROOT / "data" / "audio" / f"{slug}.json"
    if not f.exists():
        return None
    audio = json.loads(f.read_text(encoding="utf-8"))
    if not lien_valide(audio.get("url")):
        return None
    local = ROOT / "cache-podcast" / Path(audio["url"]).name
    if local.exists() and local.stat().st_size == audio.get("taille"):
        (OUT / "audio").mkdir(exist_ok=True)
        shutil.copy(local, OUT / "audio" / local.name)
        audio = dict(audio, url=f"/audio/{local.name}")
    minutes = max(1, round(audio.get("duree", 60) / 60))
    return dict(audio, duree_fr=f"{minutes} min")


def ecrire_sitemap(pages):
    # même adresse que la balise canonical : « / » plutôt que « /index.html »
    urls = "".join(
        f"<url><loc>{URL_SITE}/{'' if p == 'index.html' else p}</loc>"
        + (f"<lastmod>{d.strftime('%Y-%m-%dT%H:%M:%SZ')}</lastmod>" if d else "")
        + "</url>"
        for p, d in pages)
    (OUT / "sitemap.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        f'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">{urls}</urlset>', encoding="utf-8")


def ecrire_sitemap_actualites(contenus, maintenant):
    """Plan de site « Google Actualités » : les articles et synthèses des 2 derniers jours."""
    from xml.sax.saxutils import escape
    recents = [c for c in contenus if (maintenant - c["date"]).total_seconds() <= 2 * 86400][:1000]
    urls = "".join(
        f"<url><loc>{URL_SITE}/article/{c['slug']}.html</loc><news:news>"
        f"<news:publication><news:name>{NOM_SITE}</news:name><news:language>fr</news:language></news:publication>"
        f"<news:publication_date>{c['date'].strftime('%Y-%m-%dT%H:%M:%S+00:00')}</news:publication_date>"
        f"<news:title>{escape(c['titre'])}</news:title></news:news></url>"
        for c in recents)
    (OUT / "sitemap-actualites.xml").write_text(
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
        f'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9">{urls}</urlset>', encoding="utf-8")


IMAGES_PARTAGE = 80    # nombre de contenus récents qui ont leur propre image d'aperçu
EPISODES_LOCAUX = 14   # derniers épisodes servis depuis askaninfo.com (les autres depuis GitHub)


def lire_episodes(contenus):
    """Épisodes de la revue de presse dont le MP3 existe (data/podcast/<nom>.json)."""
    episodes = []
    for f in sorted((ROOT / "content" / "podcast").glob("[!_]*.md"), reverse=True):
        meta_audio = ROOT / "data" / "podcast" / f"{f.stem}.json"
        m = re.match(r"^---\n(.*?)\n---\n(.*)$", f.read_text(encoding="utf-8"), re.S)
        if not m or not meta_audio.exists():
            continue
        meta = yaml.safe_load(m.group(1)) or {}
        audio = json.loads(meta_audio.read_text(encoding="utf-8"))
        if not lien_valide(audio.get("url")):
            continue
        date = parse_date(meta.get("date", f.stem))
        local = ROOT / "cache-podcast" / Path(audio["url"]).name
        if len(episodes) < EPISODES_LOCAUX and local.exists() and local.stat().st_size == audio["taille"]:
            (OUT / "podcast").mkdir(exist_ok=True)
            shutil.copy(local, OUT / "podcast" / local.name)
            audio = dict(audio, url=f"{URL_SITE}/podcast/{local.name}", relatif=f"podcast/{local.name}")
        episodes.append({
            "slug": f.stem,
            "titre": meta.get("titre", f"Revue de presse du {date_fr(date)}"),
            "date": date,
            "date_fr": date_fr(date),
            "audio": audio,
            "duree_fr": f"{audio['duree'] // 60} min {audio['duree'] % 60:02d} s",
            "sujets": [contenus[s] for s in meta.get("syntheses", []) if s in contenus],
            "texte": [p.strip() for p in m.group(2).strip().split("\n\n") if p.strip()],
        })
    return episodes


JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]


def video_locale(video):
    """Sert la vidéo depuis askaninfo.com quand elle a été récupérée (cache-podcast)."""
    local = ROOT / "cache-podcast" / Path(video["url"]).name
    if local.exists() and local.stat().st_size == video.get("taille"):
        (OUT / "video").mkdir(exist_ok=True)
        shutil.copy(local, OUT / "video" / local.name)
        return dict(video, url=f"/video/{local.name}")
    return video


def ecrire_videos(env, contenus, commun):
    """Page « Vidéo du jour » (non indexée) : les vidéos récentes à télécharger,
    avec une légende prête à copier pour TikTok et Instagram."""
    videos = []
    # par date, la plus récente d'abord ; le même jour : vidéo du jour, puis sport et wolof
    for f in sorted((ROOT / "content" / "video").glob("[!_]*.md"),
                    key=lambda f: (f.stem[:10], -len(f.stem)), reverse=True)[:10]:
        meta_f = ROOT / "data" / "video" / f"{f.stem}.json"
        m = re.match(r"^---\n(.*?)\n---", f.read_text(encoding="utf-8"), re.S)
        if not m or not meta_f.exists():
            continue
        spec = yaml.safe_load(m.group(1)) or {}
        video = json.loads(meta_f.read_text(encoding="utf-8"))
        if not lien_valide(video.get("url")):
            continue
        video = video_locale(video)
        titres = [contenus[s["synthese"]]["titre"] for s in spec.get("sujets", [])
                  if s.get("synthese") in contenus]
        legende = "\n".join([f"📰 {spec.get('accroche') or spec.get('titre', 'L’essentiel du jour')}", ""]
                            + [f"▪️ {t}" for t in titres]
                            + ["", "Toutes les sources sur askaninfo.com (lien dans la bio)",
                               "Voix de synthèse.", "",
                               "#Sénégal #Wolof #Xibaar #AskanInfo" if f.stem.endswith("-wolof")
                               else "#Sénégal #Lions #Lamb #AskanInfo" if f.stem.endswith("-sport")
                               else "#Sénégal #ActualitéSénégal #Dakar #AskanInfo"])
        # courtes vidéos, une par sujet
        sujets = []
        for i, court in enumerate(video.get("sujets", []), 1):
            c = contenus.get(court.get("synthese"))
            if not c or not lien_valide(court.get("url")):
                continue
            rub = re.sub(r"[^\wÀ-ÿ]", "", c["rubrique"])
            sujets.append({"id": f"{f.stem}-{i}", "titre": c["titre"], "video": video_locale(court),
                           "image": c.get("image") or commun["image_defaut"],
                           "lien": f"{URL_SITE}/article/{c['slug']}.html",
                           "legende": "\n".join([f"📰 {c['titre']}", "",
                                                 "Toutes les sources sur askaninfo.com (lien dans la bio)",
                                                 "Voix de synthèse.", "",
                                                 f"#Sénégal #{rub} #AskanInfo"])})
        # aperçu Facebook : la photo de l'article du premier sujet
        premier = next((contenus[s["synthese"]] for s in spec.get("sujets", [])
                        if s.get("synthese") in contenus), None)
        videos.append({"slug": f.stem, "titre": spec.get("titre", f.stem), "video": video,
                       "legende": legende, "sujets": sujets,
                       "image": (premier or {}).get("image") or commun["image_defaut"],
                       "lien": f"{URL_SITE}/article/{premier['slug']}.html" if premier else URL_SITE})
    (OUT / "video.html").write_text(env.get_template("video.html").render(
        racine="", chemin="video.html", titre_page="Vidéo du jour", videos=videos,
        **({"image_partage": videos[0]["image"]} if videos else {}), **commun),
        encoding="utf-8")


def ecrire_message_du_jour(env, contenus, episodes, commun):
    """Page « Message du jour » : un texte prêt à copier dans WhatsApp, avec les
    titres du jour le plus récent et le dernier épisode du podcast."""
    if not contenus:
        return
    jour = contenus[0]["date"].date()
    du_jour = [c for c in contenus if c["date"].date() == jour]
    lignes = [f"📰 *AskanInfo* – l'essentiel du {JOURS[jour.weekday()]} {jour.day} {MOIS[jour.month - 1]} {jour.year}", ""]
    for c in du_jour:
        lignes += [f"▪️ {c['titre']}", f"{URL_SITE}/article/{c['slug']}.html", ""]
    ep = next((e for e in episodes if e["date"].date() == jour), None)
    if ep:
        lignes += [f"🎧 La revue de presse audio ({ep['duree_fr']}) :", f"{URL_SITE}/podcast.html", ""]
    lignes += [f"Toute l'actualité : {URL_SITE}"]
    message = "\n".join(lignes)
    # Facebook n'interprète pas le gras de WhatsApp (*texte*) : on retire les astérisques.
    message_fb = re.sub(r"\*([^*\n]+)\*", r"\1", message)
    (OUT / "partage.html").write_text(env.get_template("partage.html").render(
        racine="", chemin="partage.html", titre_page="Message du jour", message=message, message_fb=message_fb,
        nb=len(du_jour), **commun), encoding="utf-8")


def items_et_archives(items):
    """Le fil récent et les mois archivés (pour retrouver la vignette d'une source ancienne)."""
    tous = list(items)
    for f in sorted((ROOT / "data" / "archives").glob("*.json")):
        try:
            tous += json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            pass
    return tous


def ecrire_archives(ecrire, items, contenus):
    """Une page par mois : synthèses et articles de la rédaction, puis tous les
    liens du fil, jour par jour (fil récent + data/archives/AAAA-MM.json)."""
    dossier = ROOT / "data" / "archives"
    tous = {i["id"]: i for i in items}
    for f in sorted(dossier.glob("*.json")) if dossier.exists() else []:
        for i in json.loads(f.read_text(encoding="utf-8")):
            if lien_valide(i.get("lien")):
                tous.setdefault(i["id"], i)
    mois = {}
    for i in tous.values():
        d = parse_date(i["date"])
        i["date_fr"] = date_fr(d)
        mois.setdefault(d.strftime("%Y-%m"), {}).setdefault(d.strftime("%Y-%m-%d"), []).append(i)
    for c in contenus:
        mois.setdefault(c["date"].strftime("%Y-%m"), {})
    liste = []
    for m in sorted(mois, reverse=True):
        annee, num = int(m[:4]), int(m[5:])
        nom = f"{MOIS[num - 1].capitalize()} {annee}"
        jours = [(f"{int(j[8:])} {MOIS[num - 1]} {annee}",
                  sorted(v, key=lambda i: i["date"], reverse=True))
                 for j, v in sorted(mois[m].items(), reverse=True)]
        une = [c for c in contenus if c["date"].strftime("%Y-%m") == m]
        ecrire(f"archives/{m}.html", "archives.html", "../", titre_page=f"Archives – {nom}",
               nom_mois=nom, une=une, jours=jours)
        liste.append((m, nom, sum(len(v) for _, v in jours), len(une)))
    ecrire("archives.html", "archives.html", "", titre_page="Archives", liste_mois=liste)


def main():
    env = Environment(loader=FileSystemLoader(ROOT / "templates"), autoescape=True)
    items = json.loads((ROOT / "data" / "items.json").read_text(encoding="utf-8")) \
        if (ROOT / "data" / "items.json").exists() else []
    masquer = ROOT / "masquer.yaml"
    masques = {str(l).strip() for l in ((yaml.safe_load(masquer.read_text(encoding="utf-8")) or {}).get("liens") or [])} \
        if masquer.exists() else set()
    items = [i for i in items if lien_valide(i.get("lien")) and i["lien"] not in masques]
    for i in items:
        i["date_fr"] = date_fr(parse_date(i["date"]))

    a_la_une = sorted(lire_contenus("articles", "article") + lire_contenus("syntheses", "synthese"),
                      key=lambda c: c["date"], reverse=True)
    presentes = {i["rubrique"] for i in items} | {c["rubrique"] for c in a_la_une}
    ORDRE = ["Politique", "Société", "Faits divers", "Sport", "Diaspora", "Économie", "Culture",
             "Afrique", "Monde", "Actualité"]
    rubriques = sorted(presentes, key=lambda r: (ORDRE.index(r) if r in ORDRE else len(ORDRE), r))
    sources = yaml.safe_load((ROOT / "medias.yaml").read_text(encoding="utf-8"))["sources"] or []
    reglages = yaml.safe_load((ROOT / "reglages.yaml").read_text(encoding="utf-8")) or {}
    goatcounter = str(reglages.get("goatcounter") or "").strip().lower()
    if goatcounter and not re.fullmatch(r"[a-z0-9-]{1,50}", goatcounter):
        print(f"  ! code GoatCounter invalide ({goatcounter!r}) : statistiques désactivées")
        goatcounter = ""

    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "article").mkdir(parents=True)
    (OUT / "rubrique").mkdir()
    (OUT / "archives").mkdir()
    shutil.copytree(ROOT / "static", OUT / "static")

    contact = str(reglages.get("contact") or CONTACT).strip()
    reseaux = []   # liens « Suivez-nous », seulement s'ils sont valides
    fb = str(reglages.get("facebook") or "").strip().lstrip("@")
    if re.fullmatch(r"[A-Za-z0-9.]{5,50}", fb):
        reseaux.append(("Facebook", f"https://www.facebook.com/{fb}"))
    wa = str(reglages.get("whatsapp") or "").strip()
    if re.fullmatch(r"https://(www\.)?whatsapp\.com/channel/[A-Za-z0-9]{10,40}", wa):
        reseaux.append(("WhatsApp", wa))
    tg = str(reglages.get("telegram") or "").strip().lstrip("@")
    if re.fullmatch(r"[A-Za-z0-9_]{5,32}", tg):
        reseaux.append(("Telegram", f"https://t.me/{tg}"))
    commun = {"image_defaut": f"{URL_SITE}/og/askaninfo.png", "nom_site": NOM_SITE, "url_site": URL_SITE, "contact": contact,
              "slogan_fort": reglages.get("slogan_fort", ""), "slogan_suite": reglages.get("slogan_suite", ""),
              "goatcounter": goatcounter, "reseaux": reseaux,
              "whatsapp_chaine": dict(reseaux).get("WhatsApp", ""), "telegram_chaine": dict(reseaux).get("Telegram", ""), "description": DESCRIPTION, "rubriques": rubriques, "slugify": slugify,
              "maj": date_fr(datetime.now(timezone.utc))}

    pages = []

    def ecrire(chemin, template, racine, date=None, **ctx):
        (OUT / chemin).write_text(env.get_template(template).render(
            racine=racine, chemin=chemin, **commun, **ctx), encoding="utf-8")
        pages.append((chemin, date))

    # images par sujet (images.yaml) : logo ou photo, jamais de cadre vide
    regles = lire_images(ROOT)
    # photos au format presse : copie entière (article) et 16:9 (cartes, partage), sans couper
    for r in regles:
        preparer_photo(r, ROOT, OUT)
    # photos des médias (vignettes de leurs flux RSS) : désactivables dans reglages.yaml
    if reglages.get("photos_medias") is False:
        for i in items:
            i.pop("image", None)
    par_lien = {i["lien"]: i for i in items_et_archives(items) if i.get("image")}
    for c in a_la_une:
        preparer_photo(c["photo"], ROOT, OUT)
        sources_synthese = [par_lien[s["url"]] for s in c["sources"] if s.get("url") in par_lien]
        c["illustration"] = (c["photo"] or image_media(sources_synthese)
                             or image_pour([c["titre"]], regles, c["rubrique"], [c["titre"], c["chapo"], c["texte"]]))
    items.sort(key=lambda i: i["date"], reverse=True)
    recents = items[:400]
    maintenant = parse_date(recents[0]["date"]) if recents else datetime.now(timezone.utc)
    # accueil : les sujets repris par le plus de médias (toutes rubriques), puis nos synthèses,
    # puis le fil regroupé par sujet (l'Afrique et le Monde ont leurs onglets)
    une_sujets, _ = sujets(recents, a_la_une, regles, maintenant)
    deja = {i["lien"] for s in une_sujets for i in s["tous"]}
    deja_syntheses = {s["synthese"]["slug"] for s in une_sujets if s["synthese"]}
    _, groupes_accueil = sujets([i for i in recents if i["rubrique"] not in ("Afrique", "Monde")
                                 and i["lien"] not in deja], a_la_une, regles, maintenant)
    est_joueur = motif_joueurs()
    est_lutte = motif_lutte()
    lions_etranger = [g for g in groupes_accueil if g["rubrique"] == "Sport" and est_joueur(g["tete"]["titre"])][:5]
    # lutte : les derniers sujets de l'arène (sur plusieurs jours), hors ceux déjà à la une
    _, groupes_sport = sujets([i for i in items if i["rubrique"] == "Sport" and i["lien"] not in deja][:150],
                              a_la_une, regles, maintenant)
    lutte = [g for g in groupes_sport if est_lutte(g["tete"]["titre"])][:5]
    liens_lutte = {i["lien"] for g in lutte for i in g["tous"]}
    ecrire("index.html", "index.html", "", une_sujets=une_sujets,
           une=[c for c in a_la_une if c["slug"] not in deja_syntheses][:9],
           lions_etranger=lions_etranger, lutte=lutte,
           groupes=[g for g in groupes_accueil if g not in lions_etranger
                    and not liens_lutte & {i["lien"] for i in g["tous"]}][:30],
           voir_tout=True, titre_page=None)
    _, tous_groupes = sujets(recents, a_la_une, regles, maintenant)
    ecrire("fil.html", "index.html", "", une_sujets=[], une=[], groupes=tous_groupes[:200],
           titre_page="Tout le fil")
    for r in rubriques:
        _, groupes_r = sujets([i for i in items if i["rubrique"] == r][:120], a_la_une, regles, maintenant)
        sections = None
        if r == "Sport":
            etranger = [g for g in groupes_r if est_joueur(g["tete"]["titre"])]
            lutte_r = [g for g in groupes_r if g not in etranger and est_lutte(g["tete"]["titre"])]
            autres = [g for g in groupes_r if g not in etranger and g not in lutte_r]
            sections = [("⚽ Les Lions à l'étranger", etranger[:25]), ("🤼 Lutte sénégalaise", lutte_r[:25]),
                        ("Équipes nationales et sport au Sénégal", autres[:40])]
        if r == "Diaspora":
            # la vie des Sénégalais de l'extérieur d'abord, la migration ensuite
            vie = [g for g in groupes_r if not MIGRATION.search(g["tete"]["titre"])]
            migration = [g for g in groupes_r if MIGRATION.search(g["tete"]["titre"])]
            sections = [("Sénégalais de l'extérieur", vie[:40]), ("Migration et émigration irrégulière", migration[:40])]
        ecrire(f"rubrique/{slugify(r)}.html", "index.html", "../", une_sujets=[],
               une=[c for c in a_la_une if c["rubrique"] == r][:12],
               groupes=groupes_r[:60], sections=sections, titre_page=r)
    image_site(OUT / "og" / "askaninfo.png")
    for n, c in enumerate(a_la_une):
        c["image"] = f"{URL_SITE}/og/askaninfo.png"
        if c["photo"]:
            # aperçu de partage : la photo choisie pour l'article
            c["image"] = URL_SITE + (c["photo"].get("carte") or c["photo"]["image"])
        elif (c.get("illustration") or {}).get("type") == "media" and lien_valide(c["illustration"].get("image")):
            # pas de photo propre : la photo du média affichée dans l'article (même image
            # que sur la page) ; désactivable avec photos_medias: false dans reglages.yaml
            c["image"] = c["illustration"]["image"]
        elif n < IMAGES_PARTAGE:
            image_article(c["titre"], c["rubrique"], "Rédaction" if c["type"] == "article" else "Synthèse",
                          OUT / "og" / f"{c['slug']}.png")
            c["image"] = f"{URL_SITE}/og/{c['slug']}.png"
    for c in a_la_une:
        a_lire = [a for a in a_la_une if a is not c and a["rubrique"] == c["rubrique"]][:4]
        c["audio"] = audio_article(c["slug"]) if c["type"] == "synthese" else None
        ecrire(f"article/{c['slug']}.html", "article.html", "../", date=c["date"], c=c, titre_page=c["titre"], a_lire=a_lire,
               image_partage=c["image"], url_page=f"{URL_SITE}/article/{c['slug']}.html")
    ecrire("sources.html", "sources.html", "", sources=sources, titre_page="Nos sources")
    ecrire_archives(ecrire, items, a_la_une)
    ecrire("a-propos.html", "a-propos.html", "", titre_page="À propos")
    ecrire("mentions-legales.html", "mentions-legales.html", "", titre_page="Mentions légales")
    episodes = lire_episodes({c["slug"]: c for c in a_la_une})
    ecrire("podcast.html", "podcast.html", "", titre_page="Podcast – La revue de presse", episodes=episodes)
    ecrire_message_du_jour(env, a_la_une, episodes, commun)
    ecrire_videos(env, {c["slug"]: c for c in a_la_une}, commun)
    ecrire("application.html", "application.html", "", titre_page="L'application", nb_hors_ligne=PAGES_HORS_LIGNE)
    (OUT / "hors-ligne.html").write_text(env.get_template("hors-ligne.html").render(
        racine="/", chemin="hors-ligne.html", titre_page="Hors connexion", **commun), encoding="utf-8")
    (OUT / "podcast.xml").write_text(env.get_template("podcast.xml").render(
        episodes=episodes[:100], **commun), encoding="utf-8")
    (OUT / ".nojekyll").touch()
    ecrire_sitemap(pages)
    ecrire_sitemap_actualites(a_la_une, datetime.now(timezone.utc))
    ecrire_pwa(OUT, a_la_une, URL_SITE, NOM_SITE, DESCRIPTION)
    (OUT / "flux.xml").write_text(env.get_template("flux.xml").render(
        une=a_la_une[:30], **commun), encoding="utf-8")
    (OUT / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {URL_SITE}/sitemap.xml\nSitemap: {URL_SITE}/sitemap-actualites.xml\n")
    print(f"Site construit : {len(a_la_une)} article(s)/synthèse(s), {len(items)} lien(s) dans le fil.")


if __name__ == "__main__":
    main()
