# Backlog FreeFPV

Niveau de preuve (§11.3) : ✅ vérifié dans le code · ⚠️ doc seule (à recouper) · 🔬 hypothèse.
Une entrée soldée est **supprimée**, pas barrée. Chaque entrée porte sa prochaine action.
Mis à jour : 2026-12-26.

## Maintenant (plafonné à 10)

- [⚠️] **Décodage live G3 (`vistarx live`).** La plomberie tourne (adaptateur usbfs
  interface 10 → ring 8 Mo → producteur ring-follow → consumer/décodeur, spans
  8 ms) et `live_complete` remonte `complete`/`loss`/`grants`, mais `grants` et
  `verified_transports` restent 0. Prochaine action : capturer un snapshot `iq` dans
  l'état armé (`za530_pro`, hold on, bw 5, tune 0xa20, gain 1, RX0) et le rejouer
  avec `vista_iq_replay_host --upper8 --second-slot-pilot --fmt s2` ; puis relancer
  le live. Voir `docs/G3_SESSION.md`. *(Dready75)*
- [⚠️] **Mur 1 — PHY + plan de données.** Aucun bloc RF Vista réel n'a encore passé
  son contrôle d'intégrité. Prochaine action : reprendre la cartographie
  référence/ressources + scrambling sur les captures gain-1. *(Dready75)*
- [⚠️] **Mur 2 — chiffrement média.** La transform de déchiffrement n'est pas
  vérifiée contre ground truth. Prochaine action : débloquer le tee
  `dmi_liveview_store`, puis `tx-known-plaintext/kp_match.py`. *(Dready75)*
- [🔬] **Tee `dmi_liveview_store` à 0 octet.** Attend une SPS post-arm ; hypothèse
  « armage à froid → trigger SPS » non testée. Prochaine action : exécuter
  `tx-known-plaintext/RUNBOOK.md` sur matériel. *(Dready75)*
- [⚠️] **Réduction temps réel Sparrow2.** 122–245 Mo/s bruts vs ~25 Mo/s USB.
  Prochaine action : réduire le flux sur l'app avant l'USB. *(Dready75)*

## Ensuite

- [🔬] **PHY V1** : numérologie exacte, grille de ressources, structure de trame —
  jamais publiées. *(Dready75)*
- [⚠️] **MAC V1** : framing, scheduling — jamais publiés. *(Dready75)*
- [🔬] **Dérivation de clés d'appairage** (A/B/A+B → clés de session) — jamais publiée. *(Dready75)*

## Plus tard

- [🔬] **Portage baseband V1** (images DSP CEVA déchiffrées) vers le Sparrow2. *(Dready75)*
- [⚠️] **Porte finale** : vidéo Vista validée à l'écran des G3 (voir `docs/RELEASE_GATE.md`). *(Dready75)*

## Entrant

(demandes reçues pendant un lot — à trier ici)
