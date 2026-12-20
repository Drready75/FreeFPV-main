# Porte de release FreeFPV

Une « release » d'une brique = la revendiquer comme **fonctionnelle**.
Cette porte s'applique avant toute revendication, et en particulier avant la
revendication finale : « le G3 décode la vidéo Vista en RF directe ».

## Règle de vérité — 🔒 non dérogeable

Ne jamais revendiquer qu'une brique fonctionne sans **preuve reproductible**.
Pour la vidéo : **décodage RF réel d'un flux Vista + vidéo validée à l'écran
des G3**, via une implémentation recevant-only revue.
Une cause s'affirme **seulement quand on l'a reproduite**.

## Marches (avant de revendiquer un progrès)

1. **Garde-fous verts** : hook anti-fuite + CI GitHub verte + suite hors-ligne
   `pytest -q lab/tests` (188 tests) + vérificateurs `tools/`.
2. **Preuve reproductible** : le test qui démontre le résultat est rejoué,
   avec avant/après (« ancien : N échecs/N, corrigé : N succès/N »), pas seulement
   « ça devrait marcher ».
3. **Négatifs préservés** : ce qui a été essayé et a échoué est consigné, pas effacé.

## Dérogations

- **Qui** : le propriétaire seul. L'IA propose, n'accorde jamais, n'écrit jamais
  la ligne elle-même.
- **Quoi** : uniquement des items non-🔒. La **règle de vérité ne se déroge pas**,
  même en urgence.
- **Trace** : motif · risque résiduel · rattrapage, consignés — jamais en silence.
- **« Pas le temps » n'est pas un motif.** On réduit le périmètre, pas la preuve.

## Porte finale — 🔒 non dérogeable

Décodage RF réel d'un flux Vista + vidéo validée à l'écran des G3, par une
implémentation recevant-only revue. **Rien d'autre ne compte comme « ça marche ».**