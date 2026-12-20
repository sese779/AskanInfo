# Sécurité

AskanInfo est un site statique (GitHub Pages) fabriqué automatiquement à partir de ce dépôt.

## Signaler une faille

Si vous trouvez un problème de sécurité (contenu injecté, lien dangereux, fuite
d'information, faille dans les workflows), écrivez à **contact@askaninfo.com** sans le
publier dans une issue. Nous répondons aussi vite que possible.

## Ce qui protège le site

- Contenu des médias (titres, extraits, liens) traité comme une donnée : échappé dans les
  pages, jamais exécuté ; HTML des articles nettoyé (nh3) ; liens limités à http et https.
- Politique de sécurité du contenu (CSP) stricte : aucun script en ligne, scripts du site
  seulement, pas de formulaires ni d'objets externes.
- Publication automatique limitée aux nouveaux textes et photos d'articles des branches de
  rédaction (scripts/integrer_syntheses.sh) ; tout autre changement passe par une
  demande de fusion relue.
- Workflows GitHub avec droits minimaux par étape ; versions des bibliothèques et des
  modèles de voix figées ; mises à jour proposées chaque mois par Dependabot.
- Aucun secret dans le dépôt : les clés sont dans les secrets GitHub.
