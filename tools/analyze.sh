#!/usr/bin/env bash
# Host-side analysis of a probe.sh dump: no device needed.
# usage: tools/analyze.sh dumps/<label>-<ts>
set -uo pipefail
d=${1:?usage: analyze.sh <dump dir>}; r="$d/analysis"; mkdir -p "$r"

echo "== identity";  grep -E '\[(ro.product.(device|model|name)|ro.build.(display.id|version.incremental)|ro.dji[^]]*version[^]]*)\]' "$d/props.txt" 2>/dev/null | head -20

# Goggles 3: which air units the firmware knows about.
for j in $(find "$d/files" -name 'dji.json' 2>/dev/null); do
  echo "== $j: multi_type_compatibility"; jq '..|objects|.multi_type_compatibility? // empty' "$j" 2>/dev/null | tee "$r/compat.json" | head -80
done

# Every pulled binary/blob: keyword hits, so the V1 (wm150/gl150) and G3 (Sparrow2) sides can be compared.
kw='wm150|wm151|gl150|gl170|wm170|vista|air ?unit|lite|hdvt|ofdm|sdr|ldpc|turbo|mcs|bandwidth|10m|20m|40m|bw_|freq|channel|pigeon|sparrow|p1_|lb2|ocusync|o1|o2|o3|o4|v1_|legacy|compat|pair|bind|aes|key|scrambl|crc|fft|cp_len|symbol|preamble|sync'
: > "$r/strings.txt"
find "$d/files" -type f | while read -r f; do
  hits=$(strings -n 5 "$f" 2>/dev/null | grep -iE "$kw" | sort -u)
  [[ -n $hits ]] && { echo "### $f ($(wc -c < "$f") B, $(file -b "$f" | cut -c1-60))"; echo "$hits" | head -400; echo; } >> "$r/strings.txt"
done
echo "== strings with keyword hits: $(grep -c '^###' "$r/strings.txt") files -> $r/strings.txt"
echo "== radio-ish processes"; grep -iE 'hdvt|sdr|modem|sparrow|pigeon|wlm|gfsk|glasses|link' "$d/ps.txt" | head -30
echo "== usb (internal modem shows here on G3)"; cat "$d/usb.txt" 2>/dev/null | head -20
