# FreeFPV — Contexte du projet

> Fichier de contexte lu en début de session. Table d'orientation : le détail
> vit dans `research/` et `README.md`, chargés à la demande — pas recopiés ici.

## 🎯 Projet
Récepteur **natif, à réception seule, en RF directe**, du lien DJI FPV
**Vista / Air Unit V1** sur **DJI Goggles 3** (`zv902`, firmware `01.00.1600`).
Objectif : voir la vidéo de l'Air Unit V1 sur l'écran des G3, **sans relais,
sans modifier l'émetteur, sans changement persistant du firmware radio**.

- Auteur original : **Eklavya Sehraway** — crédit obligatoire (MIT).
- Mainteneur : Dready75.
- Licence : **MIT** (voir `LICENSE`) ; `integrations/tinkerglass/` en AGPL-3.0-or-later.
- Matériel : Goggles 3 (zv902), Vista LT150, Goggles V1 GL150 (tests).
- Stack : Python (analyse/PHY hors-ligne), C (runtime on-device, `tools/native/`).
- Version courante : `0.1.0` (voir `VERSION`).
- Statut : **ne marche pas encore.** Deux murs restent : (1) PHY + plan de données,
  (2) chiffrement média. Aucun bloc RF Vista réel n'a passé son contrôle d'intégrité,
  aucune image n'en est sortie. Ne pas prétendre le contraire.

## 🔒 Frontières critiques
Ne **jamais** entrer dans ce dépôt : dumps de firmware DJI, captures IQ, clés de
session, secrets, médias personnels, binaires compilés, checkouts tiers vendus.
Aucun code propriétaire DJI. Liste complète : `.gitignore`.

## ⚙️ Commandes & validation
- Suite hors-ligne : `PYTHONPATH=.:lab .venv/bin/python -m pytest -q lab/tests`
  (188 tests) + les vérificateurs listés dans `README.md` § Validation.
- CI : `.github/workflows/ci.yml` rejoue le hook anti-fuite à chaque push, et
  vérifie la syntaxe Python + la cohérence de version.
- Hook : `.githooks/pre-commit` (anti-fuite) et `.githooks/pre-push` (force-push)
  (activation : `git config core.hooksPath .githooks`).
- Version : `VERSION` (+ ligne README), cohérence vérifiée en CI
  (`tools/check_version.py`). Bump au palier, pas à chaque commit.

## 🚨 Garde-fous « NE JAMAIS » (avec mécanisme)
- Publier secrets / dumps / captures / firmware / binaires → **🔴 hook + CI** (bloquant, né du bug du 2026-12-20).
- `git add -A`, `git add .`, `git commit -a` → **⚪ règle** : stager par chemin explicite.
- Émettre, modifier l'émetteur, changer durablement le firmware radio → **⚪ règle** : réception seule, RAM-only.
- Réclamer la compatibilité avant **décodage RF réel + vidéo validée** → **⚪ règle** (porte de vérité).
- Force-push vers `main` / suppression de `main` → **🔴 hook pre-push + ruleset GitHub**.

## 🧭 Conventions
- Langue de travail : français.
- Le G3 reste RAM-only (chargé par tinkerglass, effacé au redémarrage).
- Une cause s'affirme **seulement quand on l'a reproduite**.
- Préserver les résultats négatifs ; une hypothèse ancienne se labellise, ne devient pas un fait.

## 🗺️ Où chercher
| Sujet | Fichier |
|---|---|
| Constatations canoniques | `research/findings.md` |
| PHY / récepteur | `research/vista_comb_receiver.md`, `research/pilot_transport_result.md` |
| Chiffrement média (TX known-plaintext) | `tx-known-plaintext/README.md`, `tx-known-plaintext/RUNBOOK.md` |
| Briques / tests | `lab/v1lab/`, `lab/tests/` |
| Outillage | `tools/` |
| Session G3 (attacher / armer / capturer) | `docs/G3_SESSION.md`, `tools/g3_attach.ps1`, `tools/g3_up.sh` |
| Module tinkerglass (AGPL) | `integrations/tinkerglass/vista_v1_rx/` |
| Journal des versions | `README.md` |
| Porte de release | `docs/RELEASE_GATE.md` |
| Backlog | `docs/BACKLOG.md` |
| Audits | `docs/AUDITS.md` |

## 📝 Style de travail
- Topo avant de coder (choix numérotés + recommandation).
- Coder le minimum.
- Recap final structuré : cause racine · fix · avant/après · tests faits / non faits.

## 🗣️ Contrat de communication
- Pas de flatterie. Confiance taguée : `[Certain]` / `[Probable]` / `[Supposition]`.
- La vérité qui dérange en première ligne (bug non reproduit, test manquant, dette créée).
- Aucune cause affirmée sans l'avoir reproduite.
- Désaccord structuré ; une fois le propriétaire a tranché, exécuter sans re-litiger.

## 🆘 Si perdu
1. Journal des versions (`README.md`).
2. Doc du sujet (`research/`).
3. Topo au propriétaire — ne pas improviser.
