"""Version longue YouTube (16:9) d'une série : assemble ses parties en un seul film, avec chapitres.

    python histoires/film.py voix.onnx dia sortie.mp4
    python histoires/film.py voix.onnx histoires/long/sankara.yaml sortie.mp4   (film long écrit à part)

Prend histoires/<serie>-1.yaml, -2.yaml, -3.yaml… : retire l'annonce de la partie suivante à la fin
de chaque partie et l'ouverture des parties suivantes, garde le texte et les photos tels quels.
Écrit aussi sortie.chapitres.txt (horodatages à coller dans la description YouTube)."""
import sys
from pathlib import Path

import yaml

import histoire

ICI = Path(__file__).parent


def assembler(serie):
    fichiers = sorted(ICI.glob(f"{serie}-[0-9].yaml"))
    eps = [yaml.safe_load(f.read_text(encoding="utf-8")) for f in fichiers]
    plans, chapitres, sources = [], [], []
    for i, ep in enumerate(eps):
        ps = list(ep["plans"])
        if i > 0:
            ps = ps[1:]                      # ouverture « partie n sur 3 »
        if i < len(eps) - 1:
            ps = ps[:-1]                     # annonce de la partie suivante
        if i == 0:                           # titre général à la place de « partie 1 sur 3 »
            ps[0] = dict(ps[0], haut=ep["serie"])
        titre = ep["titre"].split(":", 1)[-1].strip()
        chapitres.append((len(plans), titre[0].upper() + titre[1:]))
        plans += ps
        sources += [s for s in ep.get("sources", []) if s not in sources]
    fin = plans[-1]
    if "Abonnez-vous" in fin.get("grand", ""):
        plans[-1] = dict(fin, voix="C'était Askan Histoires. Abonnez-vous pour ne pas manquer la prochaine histoire.")
    return {"titre": eps[0]["serie"], "plans": plans, "sources": sources}, chapitres


def hms(s):
    s = int(s)
    return f"{s // 60}:{s % 60:02d}" if s < 3600 else f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def charger_long(fichier):
    """Film écrit directement en version longue : les plans portant « chapitre » ouvrent un chapitre."""
    ep = yaml.safe_load(Path(fichier).read_text(encoding="utf-8"))
    chapitres = [(i, p["chapitre"]) for i, p in enumerate(ep["plans"]) if p.get("chapitre")]
    return ep, chapitres


if __name__ == "__main__":
    modele, serie, sortie = sys.argv[1:4]
    histoire.L, histoire.H = 1920, 1080
    ep, chapitres = charger_long(serie) if serie.endswith(".yaml") else assembler(serie)
    durees = histoire.main(modele, ep, sortie)
    debuts = [0.0]
    for d in durees:
        debuts.append(debuts[-1] + d + 0.35)
    lignes = [f"{hms(debuts[i])} {t}" for i, t in chapitres]
    Path(sortie).with_suffix(".chapitres.txt").write_text("\n".join(lignes) + "\n", encoding="utf-8")
    print("\n".join(lignes))
