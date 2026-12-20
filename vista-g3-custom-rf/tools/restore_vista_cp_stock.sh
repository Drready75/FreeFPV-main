#!/usr/bin/env bash
# Restore one owned Vista CP partition from an exact local stock backup.
# Destructive. Fails closed unless RESTORE_VISTA_CP=YES is set explicitly.
set -euo pipefail

usage() {
  cat <<'EOF'
usage: restore_vista_cp_stock.sh --serial SERIAL --backup FILE --partition cp|cp_2 [--verify-only] [--reboot-modem]

Required for a write:
  RESTORE_VISTA_CP=YES

The script verifies device identity, exact 48 MiB size, host/staged/pre/post
SHA-256, writes only the selected named partition, removes its staging file,
and optionally performs the stock modem reboot command.
EOF
}

SERIAL=""; BACKUP=""; PARTITION=""; VERIFY_ONLY=0; REBOOT_MODEM=0
while (($#)); do
  case "$1" in
    --serial) SERIAL=${2:?}; shift 2 ;;
    --backup) BACKUP=${2:?}; shift 2 ;;
    --partition) PARTITION=${2:?}; shift 2 ;;
    --verify-only) VERIFY_ONLY=1; shift ;;
    --reboot-modem) REBOOT_MODEM=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) echo "unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
done

[[ -n "$SERIAL" && -n "$BACKUP" ]] || { usage >&2; exit 2; }
case "$PARTITION" in cp|cp_2) ;; *) echo "partition must be cp or cp_2" >&2; exit 2;; esac
[[ -f "$BACKUP" ]] || { echo "backup not found: $BACKUP" >&2; exit 2; }
[[ $(stat -f %z "$BACKUP") == 50331648 ]] || { echo "backup must be exactly 50331648 bytes" >&2; exit 2; }

ADB=(adb -s "$SERIAL")
DEVICE=$(${ADB[@]} shell getprop ro.product.device </dev/null 2>/dev/null | tr -d '\r')
[[ "$DEVICE" == pigeon_wm150_tiny ]] || { echo "refusing non-Vista device: $DEVICE" >&2; exit 3; }

DEV="/dev/block/platform/soc/f0000000.ahb/f0400000.dwmmc0/by-name/$PARTITION"
REMOTE="/data/local/tmp/${PARTITION}.stock.restore.bin"
EXPECTED=$(shasum -a 256 "$BACKUP" | awk '{print $1}')
[[ "$EXPECTED" =~ ^[0-9a-f]{64}$ ]] || { echo "cannot hash backup" >&2; exit 3; }
SIZE=$(${ADB[@]} shell "blockdev --getsize64 '$DEV'" </dev/null 2>/dev/null | tr -d '\r')
[[ "$SIZE" == 50331648 ]] || { echo "unexpected target size: $SIZE" >&2; exit 3; }
PRE=$(${ADB[@]} shell "busybox sha256sum '$DEV'" </dev/null 2>/dev/null | tr -d '\r' | awk '{print $1}')
printf 'device=%s partition=%s expected=%s current=%s\n' "$DEVICE" "$PARTITION" "$EXPECTED" "$PRE"

if ((VERIFY_ONLY)); then
  [[ "$PRE" == "$EXPECTED" ]] || { echo "verify-only mismatch" >&2; exit 4; }
  echo "verify-only: stock hash matches"
  exit 0
fi

[[ ${RESTORE_VISTA_CP:-} == YES ]] || {
  echo "refusing write: set RESTORE_VISTA_CP=YES" >&2
  exit 5
}

cleanup() { ${ADB[@]} shell "rm -f '$REMOTE'" </dev/null >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM
${ADB[@]} push "$BACKUP" "$REMOTE" >/dev/null
STAGED=$(${ADB[@]} shell "busybox sha256sum '$REMOTE'" </dev/null 2>/dev/null | tr -d '\r' | awk '{print $1}')
[[ "$STAGED" == "$EXPECTED" ]] || { echo "staged hash mismatch" >&2; exit 6; }

${ADB[@]} shell "busybox dd if='$REMOTE' of='$DEV' bs=1048576 count=48 2>/dev/null; sync" </dev/null
POST=$(${ADB[@]} shell "busybox sha256sum '$DEV'" </dev/null 2>/dev/null | tr -d '\r' | awk '{print $1}')
printf 'post=%s\n' "$POST"
[[ "$POST" == "$EXPECTED" ]] || { echo "post-write hash mismatch" >&2; exit 7; }
cleanup
trap - EXIT INT TERM

echo "stock restore verified"
if ((REBOOT_MODEM)); then
  ${ADB[@]} shell /system/bin/modem_info.sh reboot </dev/null
  sleep 3
  ${ADB[@]} shell '/system/bin/modem_info.sh cps' </dev/null
fi
