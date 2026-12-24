"""Regroupe les articles du fil qui parlent du même événement (comme Google Actualités)
et choisit les images par sujet (images.yaml).

Le regroupement compare les mots importants des titres : deux titres vont ensemble
s'ils partagent assez de mots rares (les mots trop fréquents comme « JOJ » ou
« Dakar » sont ignorés, sinon tous les articles des Jeux seraient mis ensemble).
"""

import re
import zlib
import unicodedata
from collections import Counter
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote

import yaml

MOTS_VIDES = set("""le la les un une des du de d l au aux et ou en a dans sur pour par avec sans ce
cette ces son sa ses leur leurs qui que quoi est sont ete etre plus pas ne se s il elle ils on nous
vous y apres avant entre contre vers chez lors face selon depuis tout tous deux trois senegal
senegalais senegalaise""".split())


def normaliser(texte):
    texte = unicodedata.normalize("NFD", str(texte).lower())
    return "".join(c for c in texte if unicodedata.category(c) != "Mn")


def mots(titre):
    # 7 premières lettres : « recensés » et « recense » comptent pour le même mot
    return {m[:7] for m in re.findall(r"[a-z0-9]+", normaliser(titre))
            if len(m) > 2 and m not in MOTS_VIDES}


def _mots_complets(texte):
    return set(re.findall(r"[a-z0-9]+", normaliser(texte)))


def _proche(a, b):
    return len(a & b) / max(1, len(a | b))


def dedoublonner(items, heures=48):
    """Retire les articles identiques (items triés du plus récent au plus ancien).

    - même titre (ou presque) ET même début d'article : c'est le même article,
      republié par le même média ou repris par un autre site ;
    - on garde un seul exemplaire : de préférence celui d'un média principal, sinon le
      plus ancien (l'original) ; les autres médias sont notés dans « repris_par ».
    """
    gardes = []
    for item in reversed(items):          # du plus ancien au plus récent
        titre, extrait = _mots_complets(item["titre"]), _mots_complets(item.get("extrait") or "")
        double = None
        for g in gardes:
            if abs(_age(g) - _age(item)) > heures * 3600:
                continue
            t = _proche(titre, g["_titre"])
            e = _proche(extrait, g["_extrait"]) if extrait and g["_extrait"] else None
            if t >= 0.95 or (t >= 0.7 and e is not None and e >= 0.6):
                double = g
                break
        if double is None:
            gardes.append(dict(item, _titre=titre, _extrait=extrait, repris_par=[]))
            continue
        if item["source"] == double["source"]:
            continue                       # même média : on garde le premier
        if double.get("secondaire") and not item.get("secondaire"):
            # l'exemplaire du média principal prend la place de celui du site secondaire
            repris = double["repris_par"] + [double["source"]]
            double.clear()
            double.update(dict(item, _titre=titre, _extrait=extrait, repris_par=repris))
        elif item["source"] not in double["repris_par"]:
            double["repris_par"].append(item["source"])
    resultat = [{k: v for k, v in g.items() if not k.startswith("_")} for g in gardes]
    resultat.sort(key=lambda i: i["date"], reverse=True)
    return resultat


def _age(item):
    from datetime import datetime
    return datetime.fromisoformat(item["date"]).timestamp()


def grouper(items):
    """items triés du plus récent au plus ancien -> liste de groupes (listes d'items)."""
    signatures = [mots(i["titre"]) for i in items]
    freq = Counter(m for s in signatures for m in s)
    seuil = max(3, len(items) * 0.04)
    frequents = {m for m, n in freq.items() if n > seuil}
    groupes = []   # (signature de tête, [items])
    for item, sig in zip(items, signatures):
        sig = sig - frequents
        meilleur, score = None, 0
        for tete, membres in groupes:
            commun = len(sig & tete)
            if not commun:
                continue
            part = commun / max(1, min(len(sig), len(tete)))
            ok = (commun >= 3 and part >= 0.4) or (commun >= 2 and commun / max(len(sig), len(tete)) >= 0.5)
            if ok and part > score:
                meilleur, score = membres, part
        if meilleur is not None:
            meilleur.append(item)
        else:
            groupes.append((sig, [item]))
    return [membres for _, membres in groupes]


# Fichier d'image accepté : dans static/images/, extension d'image, sans « .. ».
# Les accents et les espaces sont permis (Pages CMS garde le nom du fichier
# envoyé) : l'adresse est encodée pour le navigateur.
IMAGE_VALIDE = re.compile(r"/static/images/[^/\\<>\"']+\.(png|jpe?g|webp)", re.I)


def illustration(racine, image, credit, type_="photo"):
    """-> {image (adresse encodée), credit, type} ou None si le fichier est invalide."""
    image, credit = str(image or "").strip(), str(credit or "").strip()
    if not (IMAGE_VALIDE.fullmatch(image) and ".." not in image and credit
            and (racine / image.lstrip("/")).is_file()):
        return None
    return {"image": quote(image), "credit": credit, "type": "logo" if type_ == "logo" else "photo"}


def _phrase(texte):
    """Texte normalisé, mots séparés par des espaces, pour chercher des mots entiers."""
    return re.sub(r"[^a-z0-9]+", " ", normaliser(str(texte))).strip()


# mots trop courants pour choisir une photo seuls : ils figurent dans la plupart des titres
TROP_LARGES = {"senegal", "senegalais", "senegalaise", "senegalaises", "dakar", "afrique",
               "africain", "africaine", "etat", "gouvernement", "president", "presidente",
               "ministre", "pays", "national", "nationale", "monde", "sport", "politique",
               "economie", "societe", "culture", "actualite", "diaspora"}


def lire_images(racine):
    """images.yaml -> liste de règles valides {mots, tous, secours, image, type, credit}.
    mots_cles : un seul suffit, cherché dans le titre ;
    tous_les_mots : tous doivent être présents, cherchés dans le titre, le chapô et le texte."""
    f = racine / "images.yaml"
    if not f.exists():
        return []
    regles = []
    for r in (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("images") or []:
        if not isinstance(r, dict) or r.get("actif") is False:
            continue
        listes = []
        for champ in ("mots_cles", "tous_les_mots"):
            v = r.get(champ) or []
            v = [v] if isinstance(v, str) else v
            # une case par mot, ou plusieurs mots dans une case séparés par une virgule ou un +
            v = [m for c in v for m in re.split(r"[,+;]", str(c))]
            listes.append([_phrase(c) for c in v if _phrase(c)])
        cles, tous = listes
        larges = [c for c in cles if c in TROP_LARGES]
        if larges:
            # un mot comme « Sénégal » mettrait cette photo sur presque tous les articles
            print(f"  ! images.yaml : mot-clé trop général ignoré ({', '.join(larges)}) pour {r.get('image')}")
            cles = [c for c in cles if c not in TROP_LARGES]
        secours = str(r.get("secours_rubrique") or "").strip()
        img = illustration(racine, r.get("image"), r.get("credit"), r.get("type"))
        if not (img and (cles or tous or secours)):
            print(f"  ! images.yaml : règle ignorée (image absente, crédit ou mots-clés manquants) : {r.get('image') or r}")
            continue
        regles.append({"mots": cles, "tous": tous, "secours": secours, **img})
    return regles


def image_pour(titres, regles, rubrique=None, complet=None):
    """Photo d'un article, dans cet ordre :
    1. une règle « tous les mots » dont chaque mot est dans le titre, le chapô ou le texte
       (complet) : la plus précise, donc prioritaire ;
    2. une règle « mots-clés » dont un mot est dans le titre ;
    3. la photo de secours de la rubrique."""
    if complet:
        plein = " " + " ".join(_phrase(t) for t in complet if t) + " "
        for r in regles:
            if r.get("tous") and all(f" {m} " in plein for m in r["tous"]):
                return r
    texte = " " + " ".join(_phrase(t) for t in titres if t) + " "
    for r in regles:
        for c in r["mots"]:
            if f" {c} " in texte:
                return r
    if rubrique:
        # plusieurs photos de secours possibles par rubrique : on en choisit une selon
        # le titre (toujours la même pour un article donné), pour varier les images
        secours = [r for r in regles if r.get("secours") == rubrique]
        if secours:
            return secours[zlib.crc32(" ".join(titres).encode("utf-8")) % len(secours)]
    return None


def image_media(items):
    """Vignette fournie par le flux RSS d'un des médias du sujet (un média principal
    d'abord). L'image reste sur le site du média : on affiche son adresse, avec le
    nom du média en crédit et un lien vers son article."""
    for i in sorted(items, key=lambda i: bool(i.get("secondaire"))):
        if i.get("image"):
            return {"image": i["image"], "credit": f"Photo : {i['source']}", "type": "media", "lien": i["lien"]}
    return None


def sujets(items, contenus, regles, maintenant, nb_une=5, heures=36):
    """-> (sujets à la une, tous les groupes) ; chaque sujet est un dict prêt pour le gabarit."""
    synthese_par_lien = {}
    for c in contenus:
        for s in c.get("sources") or []:
            synthese_par_lien.setdefault(s["url"], c)

    def habiller(g):
        vus, un_par_media = set(), []
        for i in g:
            if i["source"] not in vus:
                vus.add(i["source"])
                un_par_media.append(i)
        synthese = next((synthese_par_lien[i["lien"]] for i in g if i["lien"] in synthese_par_lien), None)
        # la tête du sujet : de préférence un média principal
        principaux = [i for i in un_par_media if not i.get("secondaire")]
        if principaux and principaux[0] is not un_par_media[0]:
            un_par_media.remove(principaux[0])
            un_par_media.insert(0, principaux[0])
        # mots-clés des photos : cherchés dans le titre affiché seulement (celui de la synthèse,
        # sinon celui de la tête du sujet), pas dans les autres titres ni dans le chapô
        titres = [synthese["titre"] if synthese else un_par_media[0]["titre"]]
        # « tous les mots » : la synthèse entière, sinon les titres et extraits du sujet
        complet = ([synthese["titre"], synthese.get("chapo"), synthese.get("texte")] if synthese
                   else [t for i in g for t in (i["titre"], i.get("extrait"))])
        return {"tete": un_par_media[0], "autres": un_par_media[1:], "tous": g, "nb_medias": len(un_par_media),
                "nb_principaux": len(principaux), "secondaire": not principaux,
                "rubrique": g[0]["rubrique"], "synthese": synthese,
                "image": (synthese or {}).get("photo") or image_media(un_par_media)
                         or image_pour(titres, regles, g[0]["rubrique"], complet)}

    # les groupes qui renvoient à la même synthèse parlent du même événement : on les réunit,
    # pour ne pas afficher deux fois la même synthèse (et la même photo) à l'accueil
    bruts, par_synthese = [], {}
    for g in grouper(dedoublonner(items)):
        cle = next((id(synthese_par_lien[i["lien"]]) for i in g if i["lien"] in synthese_par_lien), None)
        if cle is not None and cle in par_synthese:
            par_synthese[cle].extend(g)
            continue
        if cle is not None:
            par_synthese[cle] = g
        bruts.append(g)
    for g in bruts:
        g.sort(key=lambda i: i["date"], reverse=True)
    groupes = [habiller(g) for g in bruts]
    limite = (maintenant - timedelta(hours=heures)).isoformat()
    # à la une : au moins 2 médias principaux (les sources secondaires complètent la carte)
    candidats = [s for s in groupes if s["nb_principaux"] >= 2 and s["tete"]["date"] >= limite]
    candidats.sort(key=lambda s: (s["nb_principaux"], s["nb_medias"], s["tete"]["date"]), reverse=True)
    une, images_vues = candidats[:nb_une], set()
    for s in une:
        # une photo déjà montrée plus haut à la une n'est pas répétée
        cle = s["image"]["image"] if s["image"] else None
        if cle in images_vues:
            s["image"] = None
        elif cle:
            images_vues.add(cle)
    return une, groupes
