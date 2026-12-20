#!/system/bin/sh
# scripts/v1_up.sh - bring up the SOURCE + HOST side on the rooted V1 goggles.
# REFERENCE / NOT RUN YET. Review every step before executing on-device; items marked
# <<VERIFY>> are device-specifics to confirm once the G3 is cabled in.
#
# Flow: free the media bus -> switch USB to host -> find the cabled G3 -> tap + stream.
set -eu

BIN=/data/local/tmp                 # where v1_tap and v1_usb_send get pushed (at install time)
DWC3_MODE=/sys/kernel/debug/f0100000.usb/mode   # reads "device" today; dual-role confirmed

echo "[v1_up] 1. free /dev/dmi_media_control (stop stock live view briefly)"
setprop ctl.stop dji_glasses; sleep 2

echo "[v1_up] 2. switch USB controller to host mode"
# DWC3 debugfs role switch. <<VERIFY>> exact node name + that host mode sources Vbus to the G3.
echo host > "$DWC3_MODE" || echo "[v1_up] WARN: could not set host mode ($DWC3_MODE)"
sleep 2

echo "[v1_up] 3. locate the cabled G3 (DJI idVendor 2ca3) on usbfs"
G3=""
for d in /sys/bus/usb/devices/*; do
  [ -f "$d/idVendor" ] || continue
  if [ "$(cat "$d/idVendor" 2>/dev/null)" = "2ca3" ]; then
    busnum=$(cat "$d/busnum"); devnum=$(cat "$d/devnum")
    G3=$(printf "/dev/bus/usb/%03d/%03d" "$busnum" "$devnum")
    echo "[v1_up]    found G3 at $G3 (product $(cat "$d/idProduct"))"
    break
  fi
done
[ -n "$G3" ] || { echo "[v1_up] ERROR: no G3 enumerated. Is host mode + Vbus working?"; exit 1; }

# <<VERIFY>> the G3's bulk interface number + bulk-OUT endpoint from its descriptors:
#   cat /sys/bus/usb/devices/<path>/<iface>/bInterfaceNumber ; .../ep_XX/bEndpointAddress
IFACE="${IFACE:-0}"
EP_OUT="${EP_OUT:-0x01}"

echo "[v1_up] 4. tap Vista re-encode -> framed H.264 -> USB bulk OUT to the G3"
"$BIN/v1_tap" - 102 | "$BIN/v1_usb_send" "$G3" "$IFACE" "$EP_OUT"
# restore stock on exit:  setprop ctl.start dji_glasses ; echo device > "$DWC3_MODE"
