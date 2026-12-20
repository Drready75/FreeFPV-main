#!/usr/bin/env bash
# Take N IQ snapshots with AnalG3N's hook (must be ANALOG_HOOKED: s2_rf_switch.sh setup) and pull them.
# usage: [ADB="adb -t 1"] tools/capture.sh <label> <MHz> [count=10] [bw=5] [ant=0x04]
#   MHz → nf with MHz = nf + 3186.5 (Sparrow2 band-4 tables; nf integer, so x.5 MHz centres)
# Each snapshot: 1,310,720 B = 163,840 samples = 5.33 ms at 30.72 MSPS (bw=5). Format "s2" in v1lab.
set -euo pipefail
label=${1:?label}; mhz=${2:?MHz}; count=${3:-10}; bw=${4:-5}; ant=${5:-0x04}
root=$(cd "$(dirname "$0")/.." && pwd); out="$root/captures/$label"; mkdir -p "$out"
CTL=/data/local/tmp/s2_usb3_ctl
ADB=${ADB:-adb}   # with two goggles attached: ADB="adb -t 1"
nf=$(python3 -c "import math; print(hex(math.floor($mhz - 3186.5 + 0.5)))")
$ADB shell "sh /data/local/tmp/odji/s2_rf_switch.sh status" | grep -q ANALOG_HOOKED || { echo "hook not active" >&2; exit 1; }
$ADB shell "$CTL bw $bw && $CTL tune $nf" | tee "$out/tune.txt"
# st=0 means the DMA never started and the buffer is stale (a previous capture): tune 4 codes away and
# back, then retry. Seen often right after a tune.
away=$(printf '0x%x' $(( nf + 4 )))
i=0; tries=0
while (( i < count && tries < count * 6 )); do
  tries=$((tries + 1))
  f=/data/local/tmp/${label}.iq
  st=$($ADB shell "$CTL iq $f 0x140000 0x00103100 $ant" | head -1 | sed -E 's/.*st=0x([0-9a-f]+).*/\1/')
  if [[ $st == 00000000 ]]; then $ADB shell "$CTL tune $away >/dev/null; sleep 0.5; $CTL tune $nf >/dev/null"; sleep 0.5; continue; fi
  i=$((i + 1)); $ADB pull "$f" "$out/s_$(printf %02d $i).iq" >/dev/null
done
$ADB shell "rm -f /data/local/tmp/${label}.iq"
(( i == count )) || echo "only $i of $count fresh snapshots" >&2
printf 'label=%s\nmhz=%s\nnf=%s\nbw=%s\nant=%s\nfs=30.72e6\nfmt=s2\ndate=%s\n' "$label" "$mhz" "$nf" "$bw" "$ant" "$(date -u +%FT%TZ)" > "$out/meta.txt"
echo "saved $count snapshots in $out"
