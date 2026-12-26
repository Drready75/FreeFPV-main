# Session G3 — attacher, armer, capturer

Mode d'emploi court pour amener une Goggles 3 (`e3t_zv902`, fw `01.00.1600`) à
écouter le lien Vista–V1 en réception seule, depuis WSL2 + usbipd-win.
Les scripts vivent dans `tools/` ; le détail radio est dans `research/`.

## Prérequis

- G3 allumée, branchée en **USB-C data** ; **Vista allumé et lié aux Goggles V1**
  (émetteur éteint : RMS ~4, aucune capture valide).
- WSL2 (Ubuntu) avec `adb`, `lsusb`, `python3`, `sudo` ; **usbipd-win** côté Windows
  (`winget install --exact --id dorssel.usbipd-win`).
- Un checkout OpenDJI avec `tools/root/adb_enable.py` et `sdr/s2_ap_bringup.py`.
  Les scripts le cherchent dans `ref/OpenDJI`, `../FreeFPV-main/ref/OpenDJI`,
  `~/OpenDJI` ; sinon `export ODJI_DIR=/chemin/vers/OpenDJI`.
  Ses binaires se construisent par `ref/OpenDJI/sdr/build.sh`
  (`gcc-arm-none-eabi`, `clang`, `lld` ; le NDK ne sert qu'à `vistarx_g3`).
- Menu G3 : sélection de l'aéronef → **O4 Air Unit Pro** (profil `za530_pro`).
  Le choix est persistant ; l'ADB et le hook, eux, sont volatils.

## 1. Attacher à WSL (Windows, PowerShell administrateur)

```powershell
cd <repo>
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\g3_attach.ps1
```

- Cherche `2ca3:0020` dans `usbipd list`, `bind` si « Not shared », `attach --wsl`,
  vérifie l'état, puis affiche la commande WSL.
- Options : `-BusId 2-1`, `-Distro Ubuntu`, `-Detach`.
- `-ExecutionPolicy Bypass` est **ponctuel** (processus) : la politique par défaut
  de Windows bloque les `.ps1`.
- Si la G3 s'est ré-enumérée (après `adb_enable.py`), relancer ce script.

## 2. ADB + hook + radio (WSL)

```bash
cd <repo>
bash tools/g3_up.sh --bringup --radio
```

Le script fait, dans l'ordre :

1. `lsusb` : la G3 est présente (`2ca3`).
2. ADB : démarre le serveur adb en root (`sudo adb start-server` ; le nœud usbfs
   est root-only sous WSL) ; si `adb devices` reste vide, lance
   `adb_enable.py --send --yes` (DUML sur l'interface vendor-bulk) et attend la
   ré-enumération. **L'ADB G3 est volatil** : il tombe à chaque reboot.
3. Identité : `adb shell id` (`uid=0`), puis `pigeon_current_type` qui doit être
   **`za530_pro`** (sinon : menu G3 → O4 Air Unit Pro, puis relancer avec `--bringup`).
4. `--bringup` : `ODJI_PRODUCT=e3t_zv902 python3 ./s2_ap_bringup.py` (hook M7 + LK
   Band 4 + boot AP) puis ping (`PONG`).
5. `--radio` : `hold on` → `bw 5` → `tune 0xa18` → `tune 0xa20` → `gain 1`.
   Sortie finale : `ping` et `hold status`.

Sans option, le script s'arrête après l'étape 3. Variables : `ODJI_DIR`, `ADB`
(ex. `ADB="adb -t 3"`). Après `adb_enable.py`, si WSL ne voit plus la G3 :
relancer `g3_attach.ps1` puis `g3_up.sh`.

## 3. Capture snapshot + replay hors-ligne

```bash
adb shell '/data/local/tmp/s2_usb3_ctl iq /data/local/tmp/odji/cap.iq 0x12c000 0x00103100 0x01 5'
adb pull /data/local/tmp/odji/cap.iq work/native-vista/cap.iq
work/native-vista/vista_iq_replay_host --upper8 --second-slot-pilot --fmt s2 --block-status --mac work/native-vista/cap.iq
```

- `0x12c000` = 1 228 800 o = 5 ms à 30,72 MS/s ; `cfg 0x00103100` (post-filtre) ;
  `0x01` = RX0 ; `5` = 5 subframes (bw 5).
- `--upper8 --second-slot-pilot` = vue +8 MHz (`tune 0xa20`), pilote du 2e slot.
- Attendu : `IQ_CAPTURE … len=1228800` puis `verified grants: N; complete nonzero
  packets: …`.
- Un `len=614400` = 5 × 122 880 → le RX est en **bw 4** : refaire `bw 5` puis retune.

## 4. Le live (`vistarx live`)

```bash
make -C lab/native vistarx-g3 NDK=$HOME/android-ndk-r27c
RX=$(adb -d shell mktemp -d /data/local/tmp/vistarx.XXXXXXXX | tr -d '\r')
adb -d push work/native-vista/vistarx_g3 "${RX}/vistarx"
adb -d shell chmod 755 "${RX}/vistarx"
adb -d shell "VISTARX_ANT=01 ${RX}/vistarx live --spans 20"
```

`live` ouvre l'interface usbfs 10 (`2ca3:1020`), envoie `CMD_IQ_STREAM_RAW`, lit le
flux dans un ring local de 8 Mo ; le producteur ring-follow l'envoie au
consumer/décodeur par **spans de 8 ms** (`VISTARX_LIVE_SPAN_SAMPLES`). Sortie :

```
{"event":"live_complete","spans":20,"complete":…,"loss":…,"truncated":…,"grants":…,
 "loss_flags":…,"verified_transports":…,"producer_overflows":…,"producer_dropped":…}
```

Variables : `VISTARX_ANT` (hex, `01` = RX0), `VISTARX_LANE` (0/1), `VISTARX_PILOT`
(1 = 2e slot, défaut ; 0 = 1er), `VISTARX_BW`, `VISTARX_TAP`.
Les lignes `g3 source:` sur stderr disent si l'ouverture, la commande stream et la
lecture ont abouti.

## Pièges connus (relevés le 2026-12-26)

- **Profil `za530_pro` attendu.** Les captures acceptées avaient
  `pigeon_current_type=za530_pro` (`ap.img` md5
  `a55db1ccf6da3f57ec245cc937342bc3`). Avec `za530_lite` (menu « DJI o4 ») les
  mesures étaient incohérentes : `len=614400` (bw 4), spectre étroit, `grants` 0.
  Vérifier avant chaque session ; le preflight du bring-up l'affiche.
- **`ant … g3` (sonde RMS) laisse le RX en bw 4** (son code fait `CMD_SET_BW 4`).
  Après une sonde : refaire `bw 5`, puis retune.
- **`hold on`** : d'après les sessions acceptées, le search-hold était actif
  (`HOLD active=1`, `branch=0xe11ae11b`, `clamp=0xbf004608`). Sans lui le RX est
  coupé par le cycle de search O4 (capture = signal puis silence). `rxpwr`
  (`0x52041018`) doit passer ≥ `0x1000` ; `rxpwr=0x2c` signale un RX inactif.
  `g3_up.sh --radio` l'active.
- **Ordre radio** : `hold on` → `bw 5` → `tune 0xa18` → `tune 0xa20` → `gain 1`.
  Un `tune` vers le même nf renvoie `lock_ms=0` (no-op) : ne pas en conclure que le
  réglage a été ré-appliqué après un changement de bw.
- **Émetteur éteint** → rms ~4 (bruit), aucune capture valide.
- **`streamraw` interrompu** → le hook peut rester coincé (`bulk OUT rc=-110`, puis
  tout timeout) : relancer `g3_up.sh --bringup`.
- **Spans live = 8 ms.** Avec un span de 1 ms le consumer n'émet que des grants
  partant à l'offset 0 (condition `src.sample ≤ span.samples − 30720`) → `grants` 0.
- **`loss` ≠ panne** : `loss_flags` 16 = `VISTA_RX_QUEUE_OVERFLOW` (file handoff
  32 ms pleine quand le consumer est plus lent que le flux).
- **Débit** : `streamraw` mesure ~14–16 Mo/s (`--spans 20` ≈ 3 s), très en dessous
  des 245,76 Mo/s bruts du 20 MHz ; c'est la limite USB, attendue.
- **État de la preuve (2026-12-26)** : la plomberie live tourne
  (`complete`/`loss` remontent), mais `grants` et `verified_transports` restent 0 —
  le décodage live n'est **pas** démontré. Rien ici ne change
  `docs/RELEASE_GATE.md`.

## Voir aussi

- `research/g3_iq_capture_runbook.md` — capture IQ (règles, approbation).
- `research/vista_control_transport_result.md` — résultat transport « upper 8 MHz ».
- `research/unclipped_active_vista_result.md` — session active non saturée (gain 1, hold).
- `lab/README.md` — `vistarx`, `vista_iq_replay_host`, tests natifs.
- `docs/RELEASE_GATE.md` — règle de vérité.
