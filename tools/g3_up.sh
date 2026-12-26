#!/usr/bin/env bash
# g3_up.sh — remet la chaine ADB / hook / radio de la G3 en etat, depuis WSL.
#
# A lancer apres tools/g3_attach.ps1 (cote Windows, admin) :
#   bash tools/g3_up.sh                     # verifie le device, (re)active l'ADB root si besoin
#   bash tools/g3_up.sh --bringup           # + (re)charge le hook Sparrow2 (OpenDJI)
#   bash tools/g3_up.sh --bringup --radio   # + hold on, bw 5, tune 0xa20, gain 1
#
# Variables :
#   ODJI_DIR  checkout OpenDJI (contient tools/root/adb_enable.py et sdr/s2_ap_bringup.py)
#             defaut : <repo>/ref/OpenDJI, <repo>/../FreeFPV-main/ref/OpenDJI, ~/OpenDJI
#   ADB       commande adb (defaut : adb)
#
# L'ADB de la G3 est volatile : il retombe a chaque reboot. Le script le reactive
# avec adb_enable.py (DUML, scan 0x60..0x6F) si `adb devices` est vide.
# Apres cette reactivation la G3 se re-enumere : si usbipd perd l'attach,
# relance tools/g3_attach.ps1 puis ce script.
#
# Voir aussi : research/g3_iq_capture_runbook.md, work/g3-live-rx0-gain1-*/upper_view.py

set -uo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
ADB=${ADB:-adb}
CTL=/data/local/tmp/s2_usb3_ctl
DO_BRINGUP=0
DO_RADIO=0

for a in "$@"; do
  case "$a" in
    --bringup) DO_BRINGUP=1 ;;
    --radio) DO_RADIO=1 ;;
    -h|--help) sed -n '2,19p' "$0"; exit 0 ;;
    *) echo "option inconnue : $a (voir --help)" >&2; exit 2 ;;
  esac
done

say() { printf '\n== %s\n' "$*"; }
die() { echo "ERREUR: $*" >&2; exit 1; }

find_odji() {
  local c
  for c in "$REPO/ref/OpenDJI" "$REPO/../FreeFPV-main/ref/OpenDJI" "$HOME/OpenDJI" "$HOME/FreeFPV-main/ref/OpenDJI"; do
    if [ -f "$c/tools/root/adb_enable.py" ]; then echo "$c"; return 0; fi
  done
  return 1
}

if [ -z "${ODJI_DIR:-}" ]; then
  ODJI_DIR=$(find_odji || true)
fi

have_usb() { lsusb 2>/dev/null | grep -qi '2ca3'; }
have_dev() { $ADB devices -l 2>/dev/null | grep -q 'e3t_zv902'; }

root_adb() {
  sudo $ADB kill-server >/dev/null 2>&1 || true
  sudo $ADB start-server >/dev/null 2>&1 || true
  sleep 1
}

wait_dev() {
  local i
  for i in $(seq 1 15); do
    have_dev && return 0
    sleep 1
  done
  return 1
}

say "1/4 USB"
if ! have_usb; then
  die "G3 absente de WSL (lsusb sans 2ca3). Lance d'abord tools/g3_attach.ps1 (PowerShell admin)."
fi
echo "G3 visible dans WSL."

say "2/4 ADB"
if have_dev; then
  echo "ADB deja visible."
else
  root_adb
  if ! have_dev; then
    echo "ADB absent -> reactivation via adb_enable.py (DUML)..."
    [ -n "$ODJI_DIR" ] || die "OpenDJI introuvable. Exporte ODJI_DIR=/chemin/vers/OpenDJI (ex. .../FreeFPV-main/ref/OpenDJI)."
    [ -f "$ODJI_DIR/tools/root/adb_enable.py" ] || die "adb_enable.py introuvable sous $ODJI_DIR"
    sudo python3 "$ODJI_DIR/tools/root/adb_enable.py" --send --yes || die "adb_enable.py a echoue (sortie ci-dessus)."
    echo "Attente de la re-enumeration de la G3..."
    ok=0
    for i in $(seq 1 20); do
      sleep 1
      if have_usb; then ok=1; break; fi
    done
    if [ "$ok" != 1 ]; then
      echo "La G3 s'est re-enumeree (composition acm,adb) et WSL ne la voit plus."
      echo "Relance tools/g3_attach.ps1 (PowerShell admin), puis ce script."
      exit 3
    fi
    root_adb
  fi
  wait_dev || die "ADB toujours absent (adb devices -l vide)."
fi
$ADB devices -l | sed '/^List of devices/d;/^$/d'

say "3/4 identite / profil"
idout=$($ADB shell id 2>/dev/null | tr -d '\r')
case "$idout" in
  *uid=0*)
    echo "ADB root : $idout" ;;
  *)
    echo "ADB non-root : $idout -- tentative 'adb root'"
    $ADB root >/dev/null 2>&1 || true
    sleep 1
    idout=$($ADB shell id 2>/dev/null | tr -d '\r')
    echo "$idout"
    ;;
esac

prof=$($ADB shell 'cat /cali/sdr/nvram/pigeon_current_type' 2>/dev/null | tr -d '\r')
echo "pigeon_current_type = ${prof:-?}"
if [ "$prof" != "za530_pro" ]; then
  echo "ATTENTION: profil actif '${prof:-?}' != za530_pro."
  echo "  -> sur la G3 : menu -> selection aeronef -> O4 Air Unit Pro, puis relance avec --bringup."
fi

if [ "$DO_BRINGUP" = 1 ]; then
  say "4/4 bring-up Sparrow2 (OpenDJI)"
  [ -n "$ODJI_DIR" ] || die "OpenDJI introuvable : exporte ODJI_DIR."
  ( cd "$ODJI_DIR/sdr" && ODJI_PRODUCT=e3t_zv902 python3 ./s2_ap_bringup.py ) \
    || die "bring-up en echec (sortie ci-dessus)."
  ok=0
  for i in $(seq 1 10); do
    if $ADB shell "$CTL ping" 2>/dev/null | grep -q PONG; then ok=1; break; fi
    sleep 1
  done
  [ "$ok" = 1 ] || die "hook injecte mais pas de PONG au ping."
  echo "hook OK (PONG)."
fi

if [ "$DO_RADIO" = 1 ]; then
  say "reglages radio (hold on, bw 5, tune 0xa20, gain 1)"
  $ADB shell "$CTL hold on" || die "hold on"
  $ADB shell "$CTL bw 5" || die "bw 5"
  $ADB shell "$CTL tune 0xa18" || die "tune 0a18"
  $ADB shell "$CTL tune 0xa20" || die "tune 0xa20"
  $ADB shell "$CTL gain 1" || die "gain 1"
fi

echo
echo "ping : $($ADB shell "$CTL ping" 2>/dev/null | tr -d '\r')"
echo "hold : $($ADB shell "$CTL hold status" 2>/dev/null | tr -d '\r')"
if [ "$DO_RADIO" != 1 ]; then
  echo "(pour armer la radio : ajoute --radio ; pour le hook : --bringup)"
fi
