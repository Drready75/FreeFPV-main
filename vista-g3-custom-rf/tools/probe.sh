#!/usr/bin/env bash
# Read-only inventory of a connected DJI device over ADB (Goggles 3, Goggles V1, Air Unit V1, Vista).
# Never writes to the device: only getprop, cat of regular /proc,/sys,/system,/vendor files, ls, find, ps, adb pull.
# Never opens /dev nodes, /proc/kmsg, or runs any DJI script.
#
# usage: tools/probe.sh <label> [adb-serial]        e.g. tools/probe.sh g3   |   tools/probe.sh vista 0123abcd
#        PULL=0 tools/probe.sh g3                   # inventory only, no file pulls
set -uo pipefail

label=${1:?usage: probe.sh <label> [adb-serial]}
serial=${2:-}
root=$(cd "$(dirname "$0")/.." && pwd)
out="$root/dumps/$label-$(date +%Y%m%d-%H%M%S)"
mkdir -p "$out/files"

# DJI goggles can share one placeholder serial: pass t:<transport_id> (from `adb devices -l`).
A=(adb); if [[ $serial == t:* ]]; then A+=(-t "${serial#t:}"); elif [[ -n $serial ]]; then A+=(-s "$serial"); fi
n=$("${A[@]}" devices | awk 'NR>1 && $2=="device"' | wc -l | tr -d ' ')
if [[ -z $serial && $n -ne 1 ]]; then echo "need exactly one adb device (found $n); pass a serial" >&2; "${A[@]}" devices; exit 1; fi

sh_() { "${A[@]}" shell "$1" 2>&1; }
cap() { local name=$1; shift; echo "== $name"; sh_ "$*" > "$out/$name.txt"; }

echo "probing into $out"
cap whoami      'id; uname -a; cat /proc/version'
cap props       'getprop'
cap cpuinfo     'cat /proc/cpuinfo; cat /proc/meminfo | head -5'
cap dt          'cat /proc/device-tree/compatible 2>/dev/null | tr "\0" "\n"; cat /proc/device-tree/model 2>/dev/null; echo'
cap mounts      'cat /proc/mounts; df 2>/dev/null'
cap partitions  'cat /proc/partitions; ls -l /dev/block/by-name /dev/block/platform/*/by-name 2>/dev/null'
cap ps          'ps -A -o pid,ppid,user,args 2>/dev/null || ps -A 2>/dev/null || ps'
cap modules     'cat /proc/modules 2>/dev/null'
cap dmesg       'dmesg 2>/dev/null'
cap interrupts  'cat /proc/interrupts'
cap net         'ip addr 2>/dev/null || ifconfig -a; cat /proc/net/dev'
cap usb         'for d in /sys/bus/usb/devices/*; do [ -f $d/idVendor ] && echo "$d $(cat $d/idVendor):$(cat $d/idProduct) $(cat $d/manufacturer 2>/dev/null) / $(cat $d/product 2>/dev/null)"; done'
cap devnodes    'ls -l /dev /dev/* 2>/dev/null'
cap bins        'ls -l /system/bin /system/xbin /vendor/bin /opt/bin /blackbox 2>/dev/null'
cap etc         'ls -lR /system/etc /vendor/etc 2>/dev/null'
cap libs        'ls -l /system/lib /system/lib64 /vendor/lib /vendor/lib64 2>/dev/null'
cap firmware    'ls -lR /vendor/firmware /vendor/modem_firmware /system/etc/firmware /lib/firmware /firmware /amt 2>/dev/null'
# Files whose names look like radio/baseband/link material, anywhere on the read-only system partitions.
cap radio_files 'find /system /vendor /amt /opt -xdev -type f 2>/dev/null | grep -iE "sdr|modem|sparrow|pigeon|hdvt|ofdm|baseband|bb_|_bb|cp_|rf_|_rf|radio|dsp|fpga|\.img$" '
cap init_rc     'cat /init*.rc /system/etc/init/*.rc /vendor/etc/init/*.rc 2>/dev/null'

[[ ${PULL:-1} == 0 ]] && { echo "inventory done (no pulls): $out"; exit 0; }

# Pull: config/compat tables, the radio-looking files above (≤64 MB each), and DJI daemons
# whose names point at video link / SDR / modem.
pull() { local f=$1; local d="$out/files$(dirname "$f")"; mkdir -p "$d"; "${A[@]}" pull "$f" "$d/" >/dev/null 2>&1 && echo "  + $f" || echo "  ! $f"; }
echo "== pulling"
for f in /system/etc/dji.json /vendor/etc/dji.json /system/build.prop /vendor/build.prop /system/etc/dji*.cfg /system/etc/*.json; do
  sh_ "[ -f $f ] && echo $f" | tr -d '\r' | grep -q . && pull "$f"
done
{ cat "$out/radio_files.txt"; grep -oE '/[^ ]*(dji_[a-z0-9_]*(hdvt|sdr|modem|link|bb|glasses|wlm|gfsk|pigeon)[a-z0-9_]*)' "$out/bins.txt"; } |
  tr -d '\r' | sort -u | while read -r f; do
    [[ -z $f ]] && continue
    sz=$(sh_ "stat -c %s '$f' 2>/dev/null || wc -c < '$f'" | tr -dc 0-9)
    [[ -n $sz && $sz -le 67108864 ]] && pull "$f" || echo "  - skip $f (${sz:-?} bytes)"
  done
# /system/bin entries from bins.txt are listed without the directory; pull the interesting ones by name.
for dir in /system/bin /vendor/bin; do
  sh_ "ls $dir 2>/dev/null" | tr -d '\r' | grep -iE '^dji_.*(hdvt|sdr|modem|link|bb|glasses|wlm|gfsk|pigeon|rf)|sparrow|sdrs' |
    while read -r b; do pull "$dir/$b"; done
done
du -sh "$out"; echo "done: $out"
