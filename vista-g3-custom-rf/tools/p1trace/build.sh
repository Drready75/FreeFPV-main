#!/usr/bin/env bash
# Build p1_dmi_trace.so for the DJI Pigeon AP (ARM32, Android/bionic) using the NDK.
# Output: p1_dmi_trace.so (dynamic shared lib; LD_PRELOAD target).
set -euo pipefail
cd "$(dirname "$0")"

NDK="${NDK:-/opt/homebrew/share/android-ndk}"
CC="$(ls "$NDK"/toolchains/llvm/prebuilt/*/bin/armv7a-linux-androideabi23-clang 2>/dev/null | head -1)"
[ -x "$CC" ] || { echo "NDK clang not found under $NDK; set NDK=..."; exit 1; }

"$CC" -O2 -fPIC -shared -Wall -o p1_dmi_trace.so p1_dmi_trace.c -ldl
file p1_dmi_trace.so
echo "built $(pwd)/p1_dmi_trace.so"
