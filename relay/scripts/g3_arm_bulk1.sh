#!/system/bin/sh
# Arm ffs.bulk1 with our descriptors, then ask init to select the composite
# that includes it. Restores acm,adb if the descriptors never land.
# Runs under setsid so it survives adbd dropping during the rebind.
LOG=/data/local/tmp/relay_arm.log
echo "arm start" >>"$LOG"
setprop ctl.stop usb_bulk_raw_01
(
  i=0
  while [ "$i" -lt 40 ]; do
    echo "try $i" >>"$LOG"
    /data/local/tmp/g3_ffs_recv /dev/usb-ffs/bulk1 >>"$LOG" 2>&1
    echo "recv exit $?" >>"$LOG"
    i=$((i+1))
    sleep 0.2
  done
) &
sleep 0.4
echo "config none" >>"$LOG"
setprop sys.usb.config none
sleep 1
echo "config full" >>"$LOG"
setprop sys.usb.config rndis,mass_storage,bulk,acm,adb
sleep 12
if grep -q "descriptors written" "$LOG"; then
  echo "KEEP full config" >>"$LOG"
else
  echo "RESTORE acm,adb" >>"$LOG"
  setprop sys.usb.config none
  sleep 1
  setprop sys.usb.config acm,adb
  setprop ctl.start usb_bulk_raw_01
fi
echo "arm done" >>"$LOG"
