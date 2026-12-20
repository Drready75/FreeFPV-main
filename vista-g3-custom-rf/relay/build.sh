#!/usr/bin/env bash
# Cross-compile the relay binaries for the DJI Pigeon / G3 AP (ARM32, Android/bionic).
# Builds into build/. Does NOT push or install anything to any device.
#
#   v1_tap        source   (V1 goggles) : DMI media tap -> framed H.264
#   v1_usb_send   xport TX (V1 goggles) : framed H.264 -> USB bulk OUT (host mode)
#   g3_ffs_recv   xport RX (G3)         : USB bulk OUT -> stdout (FunctionFS)
#   g3_sink       sink     (G3)         : framed H.264 -> DJI OMX decode -> display plane 4
set -euo pipefail
cd "$(dirname "$0")"

NDK="${NDK:-/opt/homebrew/share/android-ndk}"
API="${API:-23}"
CC="$(ls "$NDK"/toolchains/llvm/prebuilt/*/bin/armv7a-linux-androideabi${API}-clang 2>/dev/null | head -1)"
[ -x "$CC" ] || { echo "NDK clang not found under $NDK (set NDK=...)"; exit 1; }

mkdir -p build
echo "CC=$CC"

"$CC" -O2 -Wall -Isrc -o build/v1_tap       src/v1_tap.c
"$CC" -O2 -Wall -Isrc -o build/v1_usb_send  src/v1_usb_send.c
"$CC" -O2 -Wall -Isrc -o build/g3_ffs_recv  src/g3_ffs_recv.c
# bionic folds pthread + libdl into libc; no -lpthread/-ldl needed, but -ldl is harmless/explicit
"$CC" -O2 -Wall -Isrc -o build/g3_sink      src/g3_sink.c -ldl

echo "---"
for b in v1_tap v1_usb_send g3_ffs_recv g3_sink; do file "build/$b"; done
echo "OK: built into $(pwd)/build (not installed)"
