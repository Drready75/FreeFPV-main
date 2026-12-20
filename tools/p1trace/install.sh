#!/usr/bin/env bash
# Install / remove the read-only p1_dmi_trace.so into a wtfos process via the modloader
# preload.d mechanism. Fully reversible: it only adds a symlink under /opt/etc/preload.d/<proc>/
# and restarts the service; nothing is written to /system, no firmware is touched.
#
# usage:
#   install.sh  -t <transport> -p <proc> [-s <initsvc>]   install + restart
#   install.sh  -t <transport> -p <proc> [-s <initsvc>] -r   remove + restart (revert)
#
#   <proc>    the modloader-wrapped process name, e.g. dji_glasses (V1 goggles)
#             or the Vista transmit process (see research/vista_injection_notes.md)
#   <initsvc> android init service to ctl.stop/ctl.start (defaults to <proc>)
#
# The traced process writes /data/local/tmp/p1trace.{txt,bin} (tracer defaults).
set -euo pipefail
cd "$(dirname "$0")"

T=""; PROC=""; SVC=""; REMOVE=0
while getopts "t:p:s:r" o; do case $o in
  t) T="$OPTARG";; p) PROC="$OPTARG";; s) SVC="$OPTARG";; r) REMOVE=1;; esac; done
[ -n "$T" ] && [ -n "$PROC" ] || { echo "need -t <transport> -p <proc>"; exit 2; }
SVC="${SVC:-$PROC}"
ADB="adb -t $T"
PRELOAD_DIR="/opt/etc/preload.d/$PROC"
LINK="$PRELOAD_DIR/p1_dmi_trace.so"
DEST="/data/local/tmp/p1_dmi_trace.so"

restart() { $ADB shell "setprop ctl.stop $SVC"; sleep 2; $ADB shell "setprop ctl.start $SVC"; sleep 2
            echo "init.svc.$SVC = $($ADB shell getprop init.svc.$SVC | tr -d '\r')"; }

if [ "$REMOVE" = 1 ]; then
  $ADB shell "rm -f '$LINK'"
  echo "removed $LINK"
  restart
  exit 0
fi

[ -f p1_dmi_trace.so ] || { echo "build first: ./build.sh"; exit 1; }
$ADB push p1_dmi_trace.so "$DEST" >/dev/null
$ADB shell "chmod 644 '$DEST'; mkdir -p '$PRELOAD_DIR'; ln -sf '$DEST' '$LINK'; ls -l '$LINK'"
echo "linked tracer into $PRELOAD_DIR; restarting $SVC (brief video interruption)"
restart
echo "tracing live -> /data/local/tmp/p1trace.{txt,bin} on transport $T"
