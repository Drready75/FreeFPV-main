# Conservative Vista reconnect and packet-summary runbook

## Purpose and evidence boundary

Use this runbook for one normal reconnect of the user's owned Caddx Vista to
the user's already-bound Goggles V1. Goggles 3 is identified, but remains an
unchanged observer. The only capture target is the Goggles V1
`dmi_data_ip` interface.

This run can establish whether the Pigeon AP-visible IP bridge has traffic
around a stock Vista-to-Goggles-V1 reconnect. It cannot establish that the
traffic is video, expose the RF waveform, or show that Goggles 3 receives the
Vista directly. Existing research shows no `dmi_data_ip` interface on Goggles
3 and does not demonstrate a direct Vista-to-Goggles-3 RF path.

The capture is a **64-byte packet-prefix, quick-summary capture**, not a
header-only capture. A 64-byte prefix can contain initial payload bytes when
link, IP, and transport headers total less than 64 bytes. `tcpdump -q` and the
absence of `-A`, `-X`, and `-w` avoid intentional payload rendering and raw
packet storage, but tcpdump does not provide a strict metadata-only privacy
boundary. If the requirement is that no payload byte may be read or influence
output, stop and use interface counters only.

No command in this runbook pairs a device, restarts a device or service,
changes a radio setting, sends a DUSS command, reads CP memory, searches for
keys, or installs code. It does not use the Goggles 3 modem hook or deploy a
Goggles 3 module. It does not read `/blackbox` logs, firmware dumps, the local
`secrets/` tree, or intentionally display packet payloads. It never writes
`/system`, `/vendor`, `/cache`, `/amt`, a partition, NVRAM, or a boot area,
and it never runs a DJI self-test script.

## Safety boundary

The allowed live operations are:

1. Read a small, named set of identity properties.
2. Read existing link, process, log, and interface state from Goggles V1.
3. Run one harmless two-second timeout behavior probe.
4. After explicit approval, create the base directory
   `/data/local/tmp/pigeon-ip/` if absent and one fresh per-run directory on
   Goggles V1, then write one bounded packet-summary transcript and one
   tcpdump control/diagnostic text file there.
5. Pull those files and the approved state summaries to the ignored host path
   `dumps/reconnect/<run-id>/`.
6. After verifying the pull and checksums, remove only the exact transcript and
   its empty per-run directory. Remove the base directory only if this run
   created it and it is still empty.

Do not proceed from a failed read into a more invasive diagnostic. In
particular, do not use pairing controls, radio/test scripts, generic DUSS
probing, raw memory access, partition access, service stop/start commands, or
an ADB-enablement command as a workaround.

## Known identities

Compare live output where available to these previously observed values. A
mismatch is a stop condition, not a reason to alter the device.

| Device | Expected read-only identity | USB access in this run |
|---|---|---|
| Vista | `ro.product.device=pigeon_wm150_tiny`, Android 6.0 | Existing fpv.wtf WebUSB shell only; native Android ADB was not exposed in the prior session |
| Goggles V1 | `ro.product.device=pigeon_wm150_gls`, Android 6.0 | Native ADB supplied by the existing wtfos setup |
| Goggles 3 | `ro.product.device=zv902`; previously observed firmware 01.00.1600/build 38460 | Existing ADB only, if it is already visible; never enable ADB for this run |

Both goggles have previously reported the same placeholder ADB serial. Never
target either goggle by that serial when both are connected. Use the current
ADB `transport_id` with `adb -t` and re-identify after every USB
re-enumeration.

## Stop conditions

Stop without trying a workaround if any of these occurs:

- The hardware is not owned by the user or the existing Vista/V1 binding is
  uncertain.
- The Vista lacks an antenna or suitable dummy load before normal power-on.
- Any identity differs from the table, or an ADB transport cannot be mapped
  unambiguously to one physical device.
- A browser and native ADB both contend for the same USB interface and
  releasing one owner does not resolve it.
- Goggles V1 lacks `/system/bin/tcpdump`, `/system/bin/timeout`,
  `/system/bin/sleep`, `/system/bin/modem_info.sh`, or `dmi_data_ip`.
- `timeout --help` does not show support for `-s`, the exact two-second
  `timeout -s INT` behavior probe does not terminate promptly, or a tcpdump
  process is already running before this capture.
- The Vista and Goggles V1 do not regain normal stock video and fresh
  telemetry showing `sync 1` within 60 seconds of Vista power-on. Do not enter
  pairing mode.
- Link telemetry is absent, malformed, or unstable, or `dschErr` rises while
  the displayed video is visibly unstable.
- Either the host or remote run path already exists. Do not overwrite or merge
  it; generate a new run ID.
- Capture readiness is not confirmed within 10 seconds, the tcpdump command
  lacks its final packet-statistics footer, or its exact process does not stop.
- The transcript or capture diagnostics show binary data, unexpected
  payload-derived text, credentials, or key material. Stop viewing them,
  retain them only under `dumps/`, and do not copy them into a report or chat.
- Any command would need broader privileges, a service restart, a device
  restart, a radio change, or a new executable.

Goggles 3 is not required for the V1 capture. If its identity cannot be read
without changing its state, leave it out of the USB session and continue only
with the verified Vista and Goggles V1.

## 1. Physical preflight, no commands

- Work on a bench with no propellers or moving machinery.
- Confirm all three devices are the user's units by their physical labels and
  normal stock UI.
- Leave the existing Vista/V1 binding and RF settings unchanged.
- Attach the Vista antenna or dummy load before normal power-on.
- Start with the Vista powered off. Do not cycle an already-running Vista just
  to manufacture a reconnect; use the next normal power-on instead.
- Leave Goggles 3 in its stock UI. It does not join or control this run.
- Close DJI Assistant and any other program that may own these USB devices.
- Do not start if another ADB session has active work.

## 2. Host preflight, read-only

Open a fresh macOS Terminal and run every host block in this runbook in that
same shell. Do not use an editor action that executes each fence in a new
shell: later phases intentionally reuse `G1_T`, `RUN_ID`, `HOST_RUN`, and
`REMOTE_RUN`. The commands use POSIX shell syntax and work in macOS `sh`,
`bash`, or `zsh`. Do not enable `set -e`; expected timeout statuses are handled
explicitly.

Run from the repository root. These commands print to the terminal and create
no research artifact.

```sh
cd /Users/sehrawe/Downloads/vista-g3 || exit 1
REPO_ROOT=$PWD
pwd
for required_file in \
  research/findings.md \
  research/dmi_data_ip_capture_plan.md \
  research/capture-runbook.md
do
  test -f "$required_file" || { echo "missing $required_file" >&2; exit 1; }
done
for host_command in adb awk chmod date df file find git grep mkdir mv sed shasum tail tr wc; do
  command -v "$host_command" >/dev/null 2>&1 || {
    echo "missing host command: $host_command" >&2
    exit 1
  }
done
adb version || exit 1
df -h . || exit 1
git check-ignore -v dumps/reconnect/probe || {
  echo 'dumps/reconnect is not ignored' >&2
  exit 1
}
```

The last command must report the `dumps/` rule from `.gitignore`. If it does
not, stop before creating artifacts.

## 3. ADB/WebUSB ownership and ADB transport mapping

Use one USB owner per physical interface. A browser page using WebUSB and a
native ADB server must not compete for the same device.

This run deliberately does not open a Vista WebUSB shell. The Vista must be
powered for that shell, which would consume the reconnect this run is meant to
observe. Its software identity was established in the archived owned-device
session; confirm this unit by its physical label before proceeding. If that
software identity must be proved again, stop and do it in a separate read-only
session rather than cycling the Vista for this run.

Close every fpv.wtf and Tinkerglass browser page that has an active WebUSB
connection, then start native ADB:

```sh
adb start-server || exit 1
adb devices -l || exit 1
```

Do not expect the Vista to appear in this list. Prior research found that its
shell is exposed through the fpv.wtf WebUSB/DUML bridge, not a native Android
ADB interface. Do not target a guessed Vista serial.

If a later, separate session must switch from native ADB to WebUSB, first
finish all device commands and release the host ADB server:

```sh
adb kill-server || exit 1
```

After the browser disconnects and releases WebUSB, return to native ADB with:

```sh
adb start-server || exit 1
adb devices -l || exit 1
```

Every handoff invalidates saved transport IDs. If contention remains after
one owner is released, stop. Do not change USB drivers, enable an interface,
or try an unknown command.

### 3.1 Map Goggles V1 and Goggles 3 native ADB transports

Connect Goggles V1 by itself first. Read its `transport_id` from
`adb devices -l`, substitute it below, and verify the identity:

```sh
G1_T='<goggles-v1-transport-id>'
case "$G1_T" in ''|*[!0-9]*) echo 'G1_T must be the numeric transport_id' >&2; exit 1;; esac
adb -t "$G1_T" get-state || exit 1
adb -t "$G1_T" shell '
  printf "device="; getprop ro.product.device
  printf "model="; getprop ro.product.model
  printf "android="; getprop ro.build.version.release
  printf "dji_build="; getprop ro.dji.build.version
  id
' || exit 1
G1_DEVICE=$(adb -t "$G1_T" shell 'getprop ro.product.device' | tr -d '\r') || exit 1
test "$G1_DEVICE" = pigeon_wm150_gls || {
  echo "wrong G1 transport: $G1_DEVICE" >&2
  exit 1
}
```

Require `device=pigeon_wm150_gls` and Android 6.0.

Android 6 `adbd` builds may not propagate a remote shell exit status to the
host. Define this checked wrapper once in the same Terminal. It runs each later
V1 program in a remote subshell, appends a private status marker, removes that
marker from normal text output, and returns the remote status locally. Do not
replace later `v1_shell` calls with bare `adb shell` calls.

```sh
v1_shell() {
  V1_RESULT=$(adb -t "$G1_T" shell "(
$1
)
V1_REMOTE_RC=\$?
printf '\n__CAPTURE_RUNBOOK_RC__=%s\n' \"\$V1_REMOTE_RC\"
") || return 125
  V1_RESULT=$(printf '%s' "$V1_RESULT" | tr -d '\r')
  V1_STATUS_LINE=$(printf '%s\n' "$V1_RESULT" | tail -n 1)
  case "$V1_STATUS_LINE" in
    __CAPTURE_RUNBOOK_RC__=*) V1_REMOTE_RC=${V1_STATUS_LINE#*=} ;;
    *) echo 'missing Android shell status marker' >&2; return 125 ;;
  esac
  case "$V1_REMOTE_RC" in
    ''|*[!0-9]*) echo 'invalid Android shell status marker' >&2; return 125 ;;
  esac
  V1_BODY=$(printf '%s\n' "$V1_RESULT" | sed '$d')
  test -z "$V1_BODY" || printf '%s\n' "$V1_BODY"
  test "$V1_REMOTE_RC" -le 255 || return 125
  return "$V1_REMOTE_RC"
}
```

Goggles 3 is optional. If it already exposes ADB, connect it, rerun
`adb devices -l`, set its distinct transport, and verify it without changing
its state:

```sh
G3_T='<goggles-3-transport-id>'
case "$G3_T" in ''|*[!0-9]*) echo 'G3_T must be the numeric transport_id' >&2; exit 1;; esac
adb -t "$G3_T" get-state || exit 1
adb -t "$G3_T" shell '
  printf "device="; getprop ro.product.device
  printf "model="; getprop ro.product.model
  printf "android="; getprop ro.build.version.release
  printf "dji_build="; getprop ro.dji.build.version
  printf "build_id="; getprop ro.build.id
  printf "selinux="; getenforce
  id
' || exit 1
G3_DEVICE=$(adb -t "$G3_T" shell 'getprop ro.product.device' | tr -d '\r') || exit 1
test "$G3_DEVICE" = zv902 || {
  echo "wrong G3 transport: $G3_DEVICE" >&2
  exit 1
}
```

Require `device=zv902`. Do not enable G3 ADB if it is absent. Do not infer
that a permissive result was caused by this run; these commands only read the
current state.

Before every later V1 command, use `adb -t "$G1_T"`. If a device disconnects
or re-enumerates, discard both saved transport IDs, rerun `adb devices -l`,
and repeat identity verification.

## 4. Passive Goggles V1 preflight and baseline

These commands are read-only and print to the terminal. Keep the Vista off.
They also reject an already-running tcpdump so any later PID belongs to this
run.

```sh
case "$G1_T" in ''|*[!0-9]*) echo 'invalid or missing G1_T' >&2; exit 1;; esac
v1_shell '
  test "$(getprop ro.product.device)" = pigeon_wm150_gls || exit 9
  test -x /system/bin/modem_info.sh || exit 10
  test -x /system/bin/tcpdump || exit 11
  test -x /system/bin/timeout || exit 12
  test -x /system/bin/sleep || exit 13
  test -d /sys/devices/platform/pigeon-modem/net/dmi_data_ip || exit 14
  for required_command in cat chmod df getprop grep head id ip logcat ls mkdir rm rmdir tail wc; do
    command -v "$required_command" >/dev/null 2>&1 || {
      echo "missing command: $required_command" >&2
      exit 14
    }
  done
  set -C || exit 14
  printf x | grep -E "x|y" >/dev/null 2>&1 || exit 14
  ls -1A /data/local/tmp >/dev/null 2>&1 || exit 14
  for proc in /proc/[0-9]*; do
    test "$(cat "$proc/comm" 2>/dev/null)" = tcpdump || continue
    echo "tcpdump already running as ${proc##*/}" >&2
    exit 15
  done
  printf "tcpdump_path="; ls -l /system/bin/tcpdump || exit 16
  /system/bin/tcpdump -h 2>&1 | head -n 4
  printf "timeout_path="; ls -l /system/bin/timeout || exit 16
  printf "timeout_help="; /system/bin/timeout --help 2>&1
  /system/bin/tcpdump -d "ip or ip6" >/dev/null 2>&1 || exit 16
  df -h /data/local/tmp || exit 16
  /system/bin/modem_info.sh cps || exit 16
  /system/bin/modem_info.sh dmi_data_ip || exit 16
  ip -s link show dev dmi_data_ip || exit 16
' || { echo 'V1 passive preflight failed' >&2; exit 1; }
```

Confirm the timeout help mentions `-s`. The `tcpdump -d` command only compiles
the exact quoted BPF expression; it opens no capture and writes no packet.
Next, test the installed timeout applet's exact grammar and timing with a
harmless sleep. Exit status varies by Toybox, BusyBox, and old ADB shell
protocol, so elapsed time is the compatibility gate.

```sh
TIMEOUT_STARTED=$(date +%s)
v1_shell '
  test "$(getprop ro.product.device)" = pigeon_wm150_gls || exit 9
  exec /system/bin/timeout -s INT 2 /system/bin/sleep 10
'
TIMEOUT_PROBE_STATUS=$?
TIMEOUT_ELAPSED=$(($(date +%s) - TIMEOUT_STARTED))
printf 'timeout_probe_status=%s elapsed_seconds=%s\n' \
  "$TIMEOUT_PROBE_STATUS" "$TIMEOUT_ELAPSED"
case "$TIMEOUT_PROBE_STATUS" in
  0|124|130) ;;
  *) echo 'timeout returned an unexpected status; do not capture' >&2; exit 1 ;;
esac
if test "$TIMEOUT_ELAPSED" -lt 1 || test "$TIMEOUT_ELAPSED" -gt 8; then
  echo 'timeout behavior probe failed; do not capture' >&2
  exit 1
fi
```

The stock `cps` branch reads only fixed top-info state bytes, and the
`dmi_data_ip` branch reads `bridge_net_info`; do not pass a different script
argument. The interface should exist. It may show `UP`/`LOWER_UP` even before
useful traffic, so do not treat interface flags alone as proof of a Vista link.

Obtain a narrow telemetry snapshot without reading general logs. `-s` plus the
quoted `"*:S"` filter admits only the `DUSS57` tag. `-v time` preserves device
log timestamps; the device clock may be wrong, so freshness is established
later by changed `ssfn` and counters, not wall-clock agreement.

```sh
v1_shell '
  TELEMETRY=$(logcat -d -v time -s DUSS57:I "*:S" |
    grep -E "DlFreq|DlBw|DlMCS|DlTpt|dschNum|dschErr|sync|ssfn" |
    tail -n 20)
  test -n "$TELEMETRY" || exit 17
  printf "%s\n" "$TELEMETRY"
' || { echo 'no narrow V1 telemetry available' >&2; exit 1; }
```

At this point no live writes or captures have occurred. Disconnect Goggles 3
from USB before the approved phase; it is not a capture endpoint. Leave only
Goggles V1 visible to native ADB through cleanup. Run `adb devices -l` again.
If V1 re-enumerated or the listed transport differs from `G1_T`, discard the
saved value, remap V1 as in section 3.1, and repeat its identity check.

```sh
adb devices -l || exit 1
ADB_DEVICE_COUNT=$(adb devices | awk 'NR > 1 && $2 == "device" { n++ } END { print n + 0 }')
test "$ADB_DEVICE_COUNT" -eq 1 || {
  echo "expected only Goggles V1; found $ADB_DEVICE_COUNT ADB devices" >&2
  exit 1
}
G1_DEVICE=$(v1_shell 'getprop ro.product.device') || exit 1
test "$G1_DEVICE" = pigeon_wm150_gls || {
  echo 'G1_T no longer identifies Goggles V1' >&2
  exit 1
}
```

If explicit approval is not granted for the next section, stop here.

## 5. Explicit approval checkpoint

Before running another command, obtain approval for exactly this operation:

> Approve one 64-byte packet-prefix, quick-summary capture on the owned Goggles
> V1 `dmi_data_ip`, intended to stop after 120 seconds or 1,500 packets;
> approve creation of `/data/local/tmp/pigeon-ip/` if absent and one fresh
> `/data/local/tmp/pigeon-ip/reconnect-<run-id>/` directory on Goggles V1;
> approve later removal of the exact transcript, tcpdump control file, and
> empty directories created by this run; and approve storing the transcript,
> capture-control diagnostics, identity, and named state summaries under the
> ignored host path
> `/Users/sehrawe/Downloads/vista-g3/dumps/reconnect/<run-id>/`.

The 64-byte prefix can include initial payload bytes; the command writes only
tcpdump's `-q` text summaries and diagnostics, not raw packet records, and does
not intentionally render payload. This approval does not cover a raw PCAP,
ASCII/hex payload display, pairing, a restart, a service change, a radio
command, a DUSS command, a memory read, key access, or any operation on
Goggles 3.

## 6. Approved bounded capture

Run this section only after the approval above.

### 6.1 Create exact ignored and temporary paths

Use a host UTC timestamp because the device clock may be inaccurate. This
block validates the fixed-width run ID, checks the ignore rule before creating
anything, and uses plain `mkdir` for both per-run directories so collisions
fail instead of merging.

```sh
cd "$REPO_ROOT" || exit 1
case "$G1_T" in ''|*[!0-9]*) echo 'invalid or missing G1_T' >&2; exit 1;; esac
umask 077
RUN_ID="reconnect-$(date -u +%Y%m%dT%H%M%SZ)"
case "$RUN_ID" in
  reconnect-[0-9][0-9][0-9][0-9][0-9][0-9][0-9][0-9]T[0-9][0-9][0-9][0-9][0-9][0-9]Z) ;;
  *) echo 'unsafe run id' >&2; exit 1 ;;
esac
HOST_BASE="$REPO_ROOT/dumps/reconnect"
HOST_RUN="$HOST_BASE/$RUN_ID"
REMOTE_BASE='/data/local/tmp/pigeon-ip'
REMOTE_RUN="$REMOTE_BASE/$RUN_ID"
git check-ignore -q "$HOST_RUN/probe" || {
  echo 'host path is not ignored' >&2
  exit 1
}
if test -e "$HOST_BASE"; then
  test -d "$HOST_BASE" && test ! -L "$HOST_BASE" || {
    echo 'unsafe host base path' >&2
    exit 1
  }
else
  mkdir -p "$HOST_BASE" || exit 1
fi
test ! -e "$HOST_RUN" || { echo 'host run path already exists' >&2; exit 1; }
mkdir "$HOST_RUN" || exit 1
mkdir "$HOST_RUN/goggles-v1" || exit 1
chmod 700 "$HOST_RUN" "$HOST_RUN/goggles-v1" || exit 1
REMOTE_SETUP=$(
  v1_shell "
    test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
    umask 077
    BASE_CREATED=0
    if test -e '$REMOTE_BASE'; then
      test -d '$REMOTE_BASE' && test ! -L '$REMOTE_BASE' || exit 18
    else
      mkdir '$REMOTE_BASE' || exit 19
      BASE_CREATED=1
    fi
    if ! mkdir '$REMOTE_RUN'; then
      test \"\$BASE_CREATED\" = 0 || rmdir '$REMOTE_BASE'
      exit 20
    fi
    if ! chmod 700 '$REMOTE_RUN'; then
      rmdir '$REMOTE_RUN'
      test \"\$BASE_CREATED\" = 0 || rmdir '$REMOTE_BASE'
      exit 21
    fi
    printf 'base_created=%s\n' \"\$BASE_CREATED\"
  "
) || {
  echo 'remote path setup failed; no existing path was removed' >&2
  rmdir "$HOST_RUN/goggles-v1" "$HOST_RUN" 2>/dev/null || true
  exit 1
}
REMOTE_SETUP=$(printf '%s' "$REMOTE_SETUP" | tr -d '\r')
case "$REMOTE_SETUP" in
  base_created=0) REMOTE_BASE_CREATED=0 ;;
  base_created=1) REMOTE_BASE_CREATED=1 ;;
  *) echo "unexpected setup response: $REMOTE_SETUP" >&2; exit 1 ;;
esac
readonly RUN_ID HOST_BASE HOST_RUN REMOTE_BASE REMOTE_RUN REMOTE_BASE_CREATED
```

If a per-run directory exists, stop and generate a new `RUN_ID`. Do not delete,
merge, chmod, or reuse an unknown prior run. `REMOTE_BASE_CREATED` records
whether this run may later attempt to remove the empty base directory.

### 6.2 Save only the approved baseline fields

```sh
IDENTITY_PART="$HOST_RUN/goggles-v1/identity.txt.part"
if v1_shell '
  test "$(getprop ro.product.device)" = pigeon_wm150_gls || exit 9
  printf "device="; getprop ro.product.device
  printf "model="; getprop ro.product.model
  printf "android="; getprop ro.build.version.release
  printf "dji_build="; getprop ro.dji.build.version
  id
' > "$IDENTITY_PART"
then
  mv "$IDENTITY_PART" "$HOST_RUN/goggles-v1/identity.txt" || exit 1
else
  rm -f "$IDENTITY_PART"
  echo 'identity capture failed' >&2
  exit 1
fi

PRE_STATE_PART="$HOST_RUN/goggles-v1/pre-link-state.txt.part"
if {
  date -u '+host_utc=%Y-%m-%dT%H:%M:%SZ'
  v1_shell '
    test "$(getprop ro.product.device)" = pigeon_wm150_gls || exit 9
    /system/bin/modem_info.sh cps || exit 22
    /system/bin/modem_info.sh dmi_data_ip || exit 23
    ip -s link show dev dmi_data_ip || exit 24
    TELEMETRY=$(logcat -d -v time -s DUSS57:I "*:S" |
      grep -E "DlFreq|DlBw|DlMCS|DlTpt|dschNum|dschErr|sync|ssfn" |
      tail -n 20)
    test -n "$TELEMETRY" || exit 25
    printf "%s\n" "$TELEMETRY"
  '
} > "$PRE_STATE_PART"
then
  mv "$PRE_STATE_PART" "$HOST_RUN/goggles-v1/pre-link-state.txt" || exit 1
else
  rm -f "$PRE_STATE_PART"
  echo 'pre-link state capture failed' >&2
  exit 1
fi
```

Do not replace the named property list with an unrestricted `getprop` dump.
Files are renamed from `.part` only after ADB succeeds.

### 6.3 Capture the normal reconnect

Start tcpdump in a background ADB job while keeping tcpdump's packet-summary
stdout in `link-up-headers.txt` on Goggles V1. Its stderr goes to the separate
remote `capture-control.txt`, which the host polls through a second read-only
ADB shell. This works even with Android 6 ADB implementations that merge remote
stdout and stderr. The host can therefore confirm the exact
`listening on dmi_data_ip` readiness message before Vista power-on and later
require tcpdump's packet-statistics footer. This does not create a PCAP. The
quoted BPF expression remains one argument to the Android shell.

The block prompts at the readiness boundary. Press Return, wait for the
`POWER ON VISTA NOW` message, and then immediately power on the Vista normally.
Make no settings change. Observe the Goggles V1 stock UI while the block waits
for the 120-second or 1,500-packet stop. The host-side 135-second guard detects
a failed timeout but deliberately sends no broad or unverified signal.

```sh
run_reconnect_capture() {
  CAPTURE_COMPLETE=0
  CAPTURE_READY=0
  CAPTURE_STATUS='not-started'
  CAPTURE_CONTROL="$HOST_RUN/goggles-v1/capture-control.txt"
  CAPTURE_ADB_LOG="$HOST_RUN/goggles-v1/capture-adb.txt"
  CAPTURE_STATUS_FILE="$HOST_RUN/goggles-v1/capture-status.txt"
  REMOTE_CONTROL="$REMOTE_RUN/capture-control.txt"
  test ! -e "$CAPTURE_CONTROL" && test ! -e "$CAPTURE_ADB_LOG" &&
    test ! -e "$CAPTURE_STATUS_FILE" || {
    echo 'capture control path already exists' >&2
    return 1
  }

  printf 'capture_started_host_utc=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    > "$CAPTURE_STATUS_FILE" || return 1
  CAPTURE_STARTED_EPOCH=$(date +%s)
  v1_shell "
    test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
    test -d '$REMOTE_RUN' && test ! -L '$REMOTE_RUN' || exit 26
    umask 077
    set -C
    exec /system/bin/timeout -s INT 120 \\
      /system/bin/tcpdump -i dmi_data_ip -n -q -tttt -s 64 -c 1500 'ip or ip6' \\
      > '$REMOTE_RUN/link-up-headers.txt' 2> '$REMOTE_CONTROL'
  " > "$CAPTURE_ADB_LOG" 2>&1 &
  CAPTURE_ADB_PID=$!
  printf 'capture_adb_pid=%s\n' "$CAPTURE_ADB_PID" >> "$CAPTURE_STATUS_FILE"

  READY_WAIT=0
  while test "$READY_WAIT" -lt 10; do
    if v1_shell "
      test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
      grep -F 'listening on dmi_data_ip' '$REMOTE_CONTROL' >/dev/null 2>&1
    " >/dev/null 2>&1
    then
      CAPTURE_READY=1
      break
    fi
    kill -0 "$CAPTURE_ADB_PID" 2>/dev/null || break
    sleep 1
    READY_WAIT=$((READY_WAIT + 1))
  done

  if test "$CAPTURE_READY" -ne 1; then
    printf 'capture_ready=0\n' >> "$CAPTURE_STATUS_FILE"
    echo 'tcpdump readiness was not confirmed; leave the Vista off' >&2
  else
    printf 'capture_ready=1\ncapture_ready_host_utc=%s\n' \
      "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$CAPTURE_STATUS_FILE"
    printf '%s' 'tcpdump is ready. Press Return to arm the Vista power-on cue: '
    IFS= read -r _
    if ! kill -0 "$CAPTURE_ADB_PID" 2>/dev/null; then
      CAPTURE_READY=0
      printf 'capture_ended_before_power_cue=1\n' >> "$CAPTURE_STATUS_FILE"
      echo 'capture ended before the power cue; leave the Vista off' >&2
    else
      printf 'vista_power_on_cue_host_utc=%s\n' \
        "$(date -u +%Y-%m-%dT%H:%M:%SZ)" >> "$CAPTURE_STATUS_FILE"
      echo 'POWER ON VISTA NOW'
    fi
  fi

  while kill -0 "$CAPTURE_ADB_PID" 2>/dev/null; do
    CAPTURE_ELAPSED=$(($(date +%s) - CAPTURE_STARTED_EPOCH))
    test "$CAPTURE_ELAPSED" -le 135 || break
    sleep 1
  done
  if kill -0 "$CAPTURE_ADB_PID" 2>/dev/null; then
    printf 'capture_hung_after_seconds=%s\n' "$CAPTURE_ELAPSED" \
      >> "$CAPTURE_STATUS_FILE"
    echo 'capture exceeded the host guard; do not pull or clean up while it runs' >&2
    return 1
  fi

  wait "$CAPTURE_ADB_PID"
  CAPTURE_STATUS=$?
  printf 'capture_adb_status=%s\ncapture_ended_host_utc=%s\n' \
    "$CAPTURE_STATUS" "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    >> "$CAPTURE_STATUS_FILE"

  test "$CAPTURE_READY" -eq 1 || return 1
  v1_shell "
    test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
    test -f '$REMOTE_RUN/link-up-headers.txt' || exit 27
    test -f '$REMOTE_CONTROL' || exit 33
    grep -E '[0-9]+ packets captured' '$REMOTE_CONTROL' >/dev/null 2>&1 || exit 34
    for proc in /proc/[0-9]*; do
      test \"\$(cat \"\$proc/comm\" 2>/dev/null)\" = tcpdump || continue
      echo \"tcpdump remains as \${proc##*/}\" >&2
      exit 28
    done
  " || return 1
  test ! -s "$CAPTURE_ADB_LOG" || {
    echo 'ADB emitted unexpected host-side capture diagnostics' >&2
    return 1
  }
  CAPTURE_COMPLETE=1
  printf 'capture_complete=1\n' >> "$CAPTURE_STATUS_FILE"
}

if ! run_reconnect_capture; then
  echo 'capture did not complete cleanly; do not repeat the reconnect' >&2
  CAPTURE_COMPLETE=0
fi
readonly CAPTURE_CONTROL CAPTURE_ADB_LOG CAPTURE_STATUS_FILE REMOTE_CONTROL
```

An ADB status of 0, 124, or 130 can be normal depending on the installed
Toybox/BusyBox timeout and ADB shell protocol. The runbook therefore records
that status but accepts the capture only when readiness was observed, tcpdump
wrote its final packet statistics, the transcript exists, and no tcpdump
process remains. If the host guard finds a still-running process, issue no
signal from this procedure; leave the terminal and remote path intact for a
separately approved, PID-specific cleanup.

If normal video and fresh `sync 1` telemetry do not appear within 60 seconds,
let the bounded command end and follow the failed-link branch. Do not rerun a
failed reconnect during this capture.

### 6.4 Verify link state after capture

```sh
POST_STATE_PART="$HOST_RUN/goggles-v1/post-link-state.txt.part"
if {
  date -u '+host_utc=%Y-%m-%dT%H:%M:%SZ'
  v1_shell '
    test "$(getprop ro.product.device)" = pigeon_wm150_gls || exit 9
    for proc in /proc/[0-9]*; do
      test "$(cat "$proc/comm" 2>/dev/null)" = tcpdump || continue
      echo "tcpdump remains as ${proc##*/}" >&2
      exit 28
    done
    /system/bin/modem_info.sh cps || exit 22
    /system/bin/modem_info.sh dmi_data_ip || exit 23
    ip -s link show dev dmi_data_ip || exit 24
    TELEMETRY=$(logcat -d -v time -s DUSS57:I "*:S" |
      grep -E "DlFreq|DlBw|DlMCS|DlTpt|dschNum|dschErr|sync|ssfn" |
      tail -n 40)
    test -n "$TELEMETRY" || exit 25
    printf "%s\n" "$TELEMETRY"
  '
} > "$POST_STATE_PART"
then
  mv "$POST_STATE_PART" "$HOST_RUN/goggles-v1/post-link-state.txt" || exit 1
else
  rm -f "$POST_STATE_PART"
  echo 'post-link state capture failed' >&2
  exit 1
fi

v1_shell "
  test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
  test -f '$REMOTE_RUN/link-up-headers.txt' || exit 27
  wc -l -c '$REMOTE_RUN/link-up-headers.txt'
" || exit 1
```

Require normal displayed video and post-link telemetry with `sync 1`. Compare
`pre-link-state.txt` and `post-link-state.txt`: `ssfn` and link counters must
advance, and the post snapshot must not merely repeat the same buffered lines.
The `-v time` timestamps help identify repeats but need not agree with host UTC.
If telemetry is absent, unchanged, malformed, or has rising `dschErr` while
video is unstable, classify the link result as failed. A valid capture also
requires `CAPTURE_COMPLETE=1`; a transcript's mere existence is insufficient.

### 6.5 Pull, validate, and retain privately

First reassert that the saved transport is V1 and no tcpdump remains. Pull the
remote control file and transcript to new host files; never overwrite prior
capture artifacts.

```sh
v1_shell "
  test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
  for proc in /proc/[0-9]*; do
    test \"\$(cat \"\$proc/comm\" 2>/dev/null)\" = tcpdump || continue
    echo \"tcpdump remains as \${proc##*/}\" >&2
    exit 28
  done
  test -f '$REMOTE_RUN/link-up-headers.txt' || exit 27
  test -f '$REMOTE_CONTROL' || exit 33
" || { echo 'V1 identity, process, or capture-file check failed' >&2; exit 1; }

LOCAL_TRANSCRIPT="$HOST_RUN/goggles-v1/link-up-headers.txt"
test ! -e "$LOCAL_TRANSCRIPT" && test ! -e "$CAPTURE_CONTROL" || {
  echo 'local capture file already exists' >&2
  exit 1
}
adb -t "$G1_T" pull "$REMOTE_CONTROL" "$CAPTURE_CONTROL" || exit 1
adb -t "$G1_T" pull "$REMOTE_RUN/link-up-headers.txt" "$LOCAL_TRANSCRIPT" || exit 1

test -f "$LOCAL_TRANSCRIPT" && test -f "$CAPTURE_CONTROL" || exit 1
chmod 600 \
  "$HOST_RUN/goggles-v1/identity.txt" \
  "$HOST_RUN/goggles-v1/pre-link-state.txt" \
  "$HOST_RUN/goggles-v1/post-link-state.txt" \
  "$HOST_RUN/goggles-v1/capture-control.txt" \
  "$HOST_RUN/goggles-v1/capture-adb.txt" \
  "$HOST_RUN/goggles-v1/capture-status.txt" \
  "$LOCAL_TRANSCRIPT" || exit 1
if test -s "$LOCAL_TRANSCRIPT"; then
  file "$LOCAL_TRANSCRIPT" | grep -E 'text|ASCII' >/dev/null || {
    echo 'transcript is not recognized as text' >&2
    exit 1
  }
else
  echo 'transcript is empty: zero matching packet summaries'
fi
file "$CAPTURE_CONTROL" | grep -E 'text|ASCII' >/dev/null || {
  echo 'capture control file is not recognized as text' >&2
  exit 1
}
if test -s "$CAPTURE_ADB_LOG"; then
  file "$CAPTURE_ADB_LOG" | grep -E 'text|ASCII' >/dev/null || {
    echo 'ADB diagnostic file is not recognized as text' >&2
    exit 1
  }
fi
wc -l -c "$LOCAL_TRANSCRIPT"
if ! grep -E '[0-9]+ packets captured' \
  "$HOST_RUN/goggles-v1/capture-control.txt" >/dev/null
then
  echo 'capture is retained but invalid: tcpdump statistics footer is missing' >&2
fi
ARTIFACT_COUNT=$(find "$HOST_RUN" -type f | wc -l | tr -d ' ')
test "$ARTIFACT_COUNT" -eq 7 || {
  echo "unexpected pre-checksum artifact count: $ARTIFACT_COUNT" >&2
  exit 1
}
PCAP_FILES=$(find "$HOST_RUN" -type f \( -name '*.pcap' -o -name '*.pcapng' \) -print)
test -z "$PCAP_FILES" || { echo 'unexpected raw capture file' >&2; exit 1; }
(
  cd "$HOST_RUN" || exit 1
  shasum -a 256 \
    goggles-v1/identity.txt \
    goggles-v1/pre-link-state.txt \
    goggles-v1/post-link-state.txt \
    goggles-v1/capture-control.txt \
    goggles-v1/capture-adb.txt \
    goggles-v1/capture-status.txt \
    goggles-v1/link-up-headers.txt > SHA256SUMS.part || exit 1
  mv SHA256SUMS.part SHA256SUMS || exit 1
  chmod 600 SHA256SUMS || exit 1
  shasum -a 256 -c SHA256SUMS
) || exit 1
git check-ignore -v "$LOCAL_TRANSCRIPT" || exit 1
test -z "$(git status --short -- "$HOST_RUN")" || {
  echo 'host run path appears in Git status' >&2
  exit 1
}
```

`file` must identify text unless the transcript is empty, the raw-capture check
must find nothing, the ignore check must cite `dumps/`, and every checksum must
verify. This procedure deliberately does not print the transcript: `-q` is not
a strict guarantee that no payload byte influenced a decoder's text. Keep the
file private. Do not paste it into Git, an issue, a report, or chat.

Do not escalate to `tcpdump -w` or add payload flags. A raw capture requires a
new purpose, narrow filter, retention plan, and separate explicit approval.

## 7. Rollback and cleanup

This runbook makes no persistent configuration change, so rollback consists
only of confirming that the capture stopped and removing its exact remote
transcript and control file after the host pulls and checksum verification
succeed. The transcript may legitimately be empty when no packets matched.

```sh
for required_artifact in \
  "$HOST_RUN/goggles-v1/identity.txt" \
  "$HOST_RUN/goggles-v1/pre-link-state.txt" \
  "$HOST_RUN/goggles-v1/post-link-state.txt" \
  "$HOST_RUN/goggles-v1/capture-control.txt" \
  "$HOST_RUN/goggles-v1/capture-adb.txt" \
  "$HOST_RUN/goggles-v1/capture-status.txt" \
  "$HOST_RUN/goggles-v1/link-up-headers.txt" \
  "$HOST_RUN/SHA256SUMS"
do
  test -f "$required_artifact" || {
    echo "missing artifact: $required_artifact" >&2
    exit 1
  }
done
(
  cd "$HOST_RUN" || exit 1
  shasum -a 256 -c SHA256SUMS
) || { echo 'checksum verification failed; refusing cleanup' >&2; exit 1; }

v1_shell "
  test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
  test -d '$REMOTE_RUN' && test ! -L '$REMOTE_RUN' || exit 26
  for proc in /proc/[0-9]*; do
    test \"\$(cat \"\$proc/comm\" 2>/dev/null)\" = tcpdump || continue
    echo \"tcpdump remains as \${proc##*/}\" >&2
    exit 28
  done
  test -f '$REMOTE_CONTROL' || exit 33
  test -f '$REMOTE_RUN/link-up-headers.txt' || exit 27
  ENTRIES=\$(ls -1A '$REMOTE_RUN') || exit 29
  EXPECTED=\$(printf '%s\n' capture-control.txt link-up-headers.txt)
  test \"\$ENTRIES\" = \"\$EXPECTED\" || {
    echo 'remote run directory has unexpected entries' >&2
    exit 30
  }
  rm '$REMOTE_CONTROL' '$REMOTE_RUN/link-up-headers.txt' || exit 31
  rmdir '$REMOTE_RUN' || exit 32
  if test '$REMOTE_BASE_CREATED' = 1; then
    rmdir '$REMOTE_BASE' 2>/dev/null ||
      echo 'remote base retained because it is no longer empty' >&2
  fi
" || { echo 'exact remote cleanup failed; do not broaden it' >&2; exit 1; }
v1_shell "
  test \"\$(getprop ro.product.device)\" = pigeon_wm150_gls || exit 9
  test ! -e '$REMOTE_RUN'
" || exit 1
```

Never recursively delete `/data/local/tmp/pigeon-ip`. Leave the host evidence
under the ignored `dumps/` path. No Goggles 3 or Vista cleanup command is
needed because this runbook changes neither device. The `umask 077` set in the
fresh host terminal remains until that terminal is closed.

## 8. Decision branches

### A. Stable link and no captured packets

If `CAPTURE_COMPLETE=1` and the pulled transcript is empty, record this as a
valid negative result: the AP-visible `dmi_data_ip` bridge was idle, filtered,
or irrelevant under this reconnect condition. Do not conclude that Pigeon uses
no IP internally or that no video exists elsewhere.

### B. Packets only around reconnect

Only after a separately approved private review confirms that the quick-summary
text contains no payload-derived or sensitive material, classify by relative
timestamp, direction, addresses, transport protocol, ports, and packet lengths.
Treat this as a possible control-plane correlation only. Do not label it
pairing, key exchange, or video without independent evidence.

### C. Sustained packets during stable video

Only after the same private-review check, record the summary rate and endpoints.
This shows an AP-visible flow correlated with the active stock link. It does not
prove that the flow is video or expose a path for Goggles 3.

### D. Vista/V1 link fails or remains unstable

Keep `pre-link-state.txt`, `post-link-state.txt`, and any bounded transcript.
Run cleanup, then stop. Do not pair, restart, retune, send a DUSS command, or
repeat until the stock link has been restored outside this experiment.

### E. G3 is absent, unavailable over ADB, or shows unexpected state

Leave G3 out of the run. The V1 packet-summary capture remains valid because
G3 is not a capture endpoint. Do not enable ADB, load a hook, deploy a module,
or use a radio command to make G3 participate.

### F. ADB transport changes

Issue no command with the stale transport ID. If the bounded capture was
active, allow its on-device timeout to finish; do not restart or kill the ADB
server. Then run `adb devices -l`, remap each goggle by connecting and
identifying it one at a time, and repeat the named identity checks. Verify that
no tcpdump remains before pull or cleanup. Never reuse an old `transport_id`
after re-enumeration.

### G. WebUSB/ADB contention returns

Do not hand off USB ownership during an active capture. Let the on-device
bounded job finish, verify that tcpdump stopped, and complete pull and cleanup
before releasing native ADB. Outside an active capture, release the current
owner and use only one owner for that physical interface. `adb kill-server`
releases native ADB on the host; after a browser releases WebUSB,
`adb start-server` restores native ADB. Every handoff invalidates prior
transport IDs, so map identities again before any device command.

### H. Capture lifecycle check fails

If readiness is not confirmed, leave the Vista off and let the remote timeout
finish. Once no tcpdump remains, retain and checksum any diagnostic transcript,
then perform the exact cleanup. If the 135-second host guard finds the capture
still running, do not pull, delete, kill the ADB server, or signal an
unidentified process. Preserve the terminal and remote path for separately
approved, PID-specific cleanup.
