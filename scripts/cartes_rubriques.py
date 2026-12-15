"""Illustrations de secours par rubrique (static/images/rubrique-*.jpg).

Utilisées quand un article n'a ni photo propre ni photo par mot-clé : une image neutre
aux couleurs d'AskanInfo (nom de la rubrique et logo), qui ne montre rien de précis et
ne peut donc pas tromper le lecteur, contrairement à une photo de lieu prise au hasard.

  python scripts/cartes_rubriques.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
GRAS = str(ROOT / "assets" / "polices" / "DejaVuSans-Bold.ttf")
L, H = 1600, 900
JAUNE, BLANC = (253, 239, 66), (255, 255, 255)
# couleur de fond de chaque rubrique (foncées, pour un texte blanc lisible)
RUBRIQUES = {
    "Politique": (24, 52, 92), "Société": (0, 98, 72), "Faits divers": (70, 70, 78),
    "Sport": (0, 120, 60), "Diaspora": (120, 60, 20), "Économie": (20, 82, 110),
    "Culture": (110, 36, 80), "Afrique": (150, 70, 10), "Monde": (40, 40, 90),
    "Actualité": (0, 90, 50),
}


def nom_fichier(rubrique):
    simple = rubrique.lower().replace("é", "e").replace("è", "e").replace(" ", "-")
    return f"rubrique-{simple}.jpg"


def carte(rubrique, fond):
    img = Image.new("RGB", (L, H), fond)
    d = ImageDraw.Draw(img)
    # motif discret : bandes diagonales un peu plus claires
    clair = tuple(min(255, c + 14) for c in fond)
    for x in range(-H, L, 90):
        d.line([(x, H), (x + H, 0)], fill=clair, width=26)
    # bandeau jaune et logo
    d.rectangle([0, H - 22, L, H], fill=JAUNE)
    f = ImageFont.truetype(GRAS, 64)
    d.text((80, 70), "Askan", font=f, fill=BLANC)
    d.text((80 + d.textlength("Askan", font=f), 70), "Info", font=f, fill=JAUNE)
    # nom de la rubrique, centré
    taille = 150
    while True:
        f = ImageFont.truetype(GRAS, taille)
        if d.textlength(rubrique.upper(), font=f) <= L - 200 or taille <= 80:
            break
        taille -= 10
    w = d.textlength(rubrique.upper(), font=f)
    d.text(((L - w) / 2, (H - taille) / 2), rubrique.upper(), font=f, fill=BLANC)
    d.rectangle([(L - w) / 2, (H + taille) / 2 + 40, (L - w) / 2 + 160, (H + taille) / 2 + 52], fill=JAUNE)
    return img


if __name__ == "__main__":
    for rubrique, fond in RUBRIQUES.items():
        sortie = ROOT / "static" / "images" / nom_fichier(rubrique)
        carte(rubrique, fond).save(sortie, "JPEG", quality=85)
        print(sortie.relative_to(ROOT))
