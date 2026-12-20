#!/system/bin/sh
# scripts/g3_up.sh - bring up the DEVICE + SINK side on the rooted Goggles 3.
# REFERENCE / NOT RUN YET. Review before executing; <<VERIFY>> items are device-specifics.
#
# Flow: expose a FunctionFS bulk function -> receive the stream -> decode onto display plane 4.
# The sink must run in DJI's dji_services SELinux domain to reach the media/decoder/display
# stack (the adb shell domain cannot). We reuse the same runcon trick the display mods use.
set -eu

BIN=/data/local/tmp                 # where g3_ffs_recv and g3_sink get pushed (at install time)
FFS=/dev/ffs-relay
FIFO=/data/local/tmp/relay_sink.fifo

echo "[g3_up] 1. functionfs gadget function"
# <<VERIFY>> the G3 already runs a configfs gadget (its adb/DUML composite). Add a function
# to the EXISTING gadget rather than tearing it down, e.g. under /config/usb_gadget/g1:
#   mkdir -p functions/ffs.relay ; ln -s functions/ffs.relay configs/<c>.1/
# then mount functionfs for it:
mkdir -p "$FFS"
mount -t functionfs relay "$FFS" || echo "[g3_up] WARN: functionfs mount failed"

echo "[g3_up] 2. sink FIFO"
rm -f "$FIFO"; mknod "$FIFO" p

echo "[g3_up] 3. launch receiver -> FIFO, and sink (in dji_services domain) <- FIFO"
# Receiver owns the endpoints and feeds the FIFO:
"$BIN/g3_ffs_recv" "$FFS" > "$FIFO" &
RECV=$!
# <<VERIFY>> the gadget UDC is bound so the host can enumerate the function now.

# Sink decodes the FIFO onto display plane 4. runcon into dji_services so OMX can reach
# the decoder + display (same rationale as OpenG3's sim launcher).
runcon u:r:dji_services:s0 "$BIN/g3_sink" "$FIFO" 1280 720 || "$BIN/g3_sink" "$FIFO" 1280 720

kill "$RECV" 2>/dev/null || true
# restore: umount "$FFS"; remove the ffs.relay function symlink from the gadget config.
