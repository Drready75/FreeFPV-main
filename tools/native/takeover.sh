#!/system/bin/sh
# Temporary media-pipeline takeover to tap encoded H.264 off the V1 goggles.
# Uses Android init's own service control: cleanly stop dji_glasses (the decode/
# display consumer that holds the DMI media-control channel), let dvtap own the
# pipeline + start the store transfer, tap a few seconds, then ALWAYS ctl.start
# dji_glasses again. Leaves dji_hdvt_gnd / dji_sec running (the RF receiver +
# key engine). Reversible: no filesystem / flash writes.

OUT=/tmp/vid.bin
TAP_SECS=8
MAX_FRAMES=150

wait_svc() {  # wait_svc <name> <running|stopped> <tries>
  i=0
  while [ $i -lt "$3" ]; do
    [ "$(getprop init.svc.$1)" = "$2" ] && return 0
    sleep 1; i=$((i+1))
  done
  return 1
}

restore() {
  echo "--- restoring dji_glasses ---"
  setprop ctl.start dji_glasses
  wait_svc dji_glasses running 8
  echo "init.svc.dji_glasses = $(getprop init.svc.dji_glasses)"
}
trap restore EXIT INT TERM

echo "--- stopping dji_glasses ---"
setprop ctl.stop dji_glasses
if wait_svc dji_glasses stopped 10; then echo "dji_glasses stopped"; else echo "WARN: not stopped"; fi
sleep 1

echo "--- media_control state ---"
if ( : < /dev/dmi_media_control ) 2>/dev/null; then
  echo "media_control OPENABLE"; OWNER_FREE=1
else
  echo "still busy (held by another service)"; OWNER_FREE=0
fi

echo "--- tapping store transfer for ${TAP_SECS}s ---"
DVTAP_HDR=/tmp/vid.hdr DVTAP_META=/tmp/vid.begin timeout ${TAP_SECS} /tmp/dvtap "$OUT" ${MAX_FRAMES} 102 2>&1 | grep -vE 'DT_FLAGS'

echo "--- capture ---"
ls -l "$OUT" 2>&1
# trap restore() fires on exit
