# Runbook: validate the dmi_liveview_store tee, then capture the same-session triple

**Goal.** Get a **non-empty, decodable** `dmi_liveview_store` H.264 dump off the
owned Vista air unit — the pre-encryption encoder output that is byte-faithful to
what the RF records encrypt. Then, in a second phase, capture a same-session
ciphertext record + key + IV so `kp_match.py` can verify the AES-CTR transform.

Split into two phases on purpose (per review): **Phase A validates the tee with
no G3 RF capture and no session secrets.** Only if Phase A yields a non-empty dump
is **Phase B** (the full known-plaintext triple) worth the extra risk.

## The gate is confirmed; the trigger is not

Offline packetizer replay (`p1_srv_lv_strmOut` instructions, four synthetic
inputs) pins the gate exactly:

| Input to the armed branch | Branch output |
|---|---|
| IDR keyframe alone | none |
| PPS alone | none |
| **SPS** | **type-1 stream-start packet** (unlocks the branch) |
| IDR after the SPS | type-0 frame packet (normal flow) |

So the branch publishes nothing until it sees an **SPS** (`00 00 00 01`, NAL
type 7) *after* arming. Both prior runs armed into an already-running stream and
never saw one → 0 bytes. The Dec 11 boot run confirmed an open, empty file at
49 s with stable video **unobserved** — inconclusive, not a clean negative.

**Corrected premise (hardware-measured):** the Vista encoder runs **without** the
V1 (cold start, V1 off: 55 encoder updates, 123,556 bytes). Its initial SPS is
therefore emitted near Vista boot, *independent of link-up*. That means the real
question is simply: **does any SPS occur after the branch is armed?** Link-up is
one candidate trigger, and measurement has **not** shown that a V1 (re)join emits
a fresh SPS — only that it changes the output rate.

### Candidate post-arm SPS sources, cheapest first

1. **A periodic encoder SPS.** If the encoder repeats SPS at GOP/IDR boundaries,
   an armed branch catches the next one by simply waiting. Costs nothing — test
   first, with a generous window.
2. **A V1 (re)join.** Arm with the V1 off, then power the V1 on. *If* the air unit
   emits a fresh SPS for the new subscriber, the armed branch catches it.
   Unconfirmed — test second.
3. **An encoder restart** (resolution/bitrate/mode change). Guaranteed fresh SPS,
   but **out of scope** here (encoder setting change). Not used.

Phase A tests (1) then (2). A non-empty decodable dump from either validates the
tee. Still-empty after a confirmed arm + a long wait + a V1 join is a **clean
negative**: this encoder does not expose a post-arm SPS to the branch without a
restart.

## Why this is on the path to RF-on-G3 (and its honest limit)

`dmi_liveview_store` is TX-side, so a later match verifies the **cipher model**,
not a G3 picture. That is exactly the piece that unblocks a native RX decryptor:
once the AES-CTR transform is proven against ground truth, decrypting G3-side
records is a solved offline step, leaving only the PHY/throughput walls (separate
effort). Necessary, not sufficient, for RF-on-G3.

**Limit on what a match buys (measured):** the packetizer merged 18+30 and 28+20
input bytes into identical 48-byte output — it **preserves content but loses
record boundaries**. Consequences for `kp_match.py`:

* a substring hit proves the decrypted **bytes** are genuine plaintext and that
  the key/IV/counter/span are correct for *that ciphertext at that seq* — a wrong
  model yields bytes uncorrelated with the encoder output (the matcher's negative
  control shows 0-byte runs for a wrong key);
* it **cannot re-derive the record number** from the dump (boundaries are gone) —
  provenance comes from the ciphertext file + `--seq`, not from the dump;
* **one record does not fully pin the counter model.** Verify with **several
  records of differing seq and length** (`--records`) so the model is confirmed
  across block ranges, not just one span.

## Devices and roles (all owned)

| Phase | Device | Role | Interface |
|---|---|---|---|
| A | **Vista air unit** (`pigeon_wm150_tiny`) | runs `dji_shuttle`; produces the dump | `/dev/dmi_media_control`, `/dev/dmi_liveview_store` (read-only data) |
| A | **Goggles V1** | optional SPS trigger #2 (powered on *after* arm) | RF only |
| B | **Goggles 3 + Sparrow2** | same-session ciphertext (IQ) | AnalG3N IQ path |
| B | **Goggles V1** | same-session key + IV | CP elog sink (read-only) |

Phase B reuses the already-safety-reviewed procedures unchanged
(`research/g3_iq_capture_runbook.md` for IQ; `qwen/extract_keys.sh` for key + IV)
**in the same link session** as a successful Phase A. This runbook specifies only
Phase A.

## Approved writes (Phase A scope — nothing else)

On the Vista only: (1) create `/blackbox/liveview_dump/` if absent; (2) create
empty `/data/start_lv_dump`; (3) let stock `dji_shuttle` create
`uav_liveview_dump_<index>.h264`; (4) remove **only** `/data/start_lv_dump` to
request stock stop (command 105); (5) delete **only** the exact run-created
`uav_liveview_dump_*.h264` after a verified pull; (6) the previously validated
volatile ADB-enable action, once, if the transport reverts.

Out of scope → **stop instead**: any encoder/radio/resolution/bitrate/pairing/
service change, unknown DUSS/ioctl, test binary, key access on the Vista, or a
second power cycle as recovery.

## Read-only preflight (Vista)

Run the validated preflight block from
`research/dmi_video_paths_static.md#read-only-preflight` verbatim (the
`vista_shell` wrapper + `VISTA_T` selection by numeric transport, never the shared
serial). It must report: `ro.product.device = pigeon_wm150_tiny`, `id -u = 0`,
both char devices present, **no** existing marker, **no** pre-existing
`uav_liveview_dump_*.h264` (empty namespace required), exactly one `dji_shuttle`
and one `dji_hdvt_uav`, and ≥ 512 MiB free on `/blackbox`. Stop after preflight
on any failure.

## Approval gate (obtain verbatim before any write)

> Approve one Phase-A dmi_liveview_store tee-validation on my owned Vista: create
> `/blackbox/liveview_dump` if absent and empty `/data/start_lv_dump`; power the
> Vista up with the marker present and the V1 OFF; after `dji_shuttle` confirms
> the dump branch is armed, first wait up to 120 s for a periodic SPS, then power
> the V1 ON and wait up to a further 60 s; let stock `dji_shuttle` write H.264 to
> that directory; then remove only `/data/start_lv_dump` to request stop; pull and
> checksum every exact `uav_liveview_dump_*.h264` into
> `tx-known-plaintext/runs/<run-id>/`; delete only those verified remote files and
> remove the dump dir only if this run created it and it is empty. No encoder,
> radio, resolution, bitrate, pairing, or service change; no key access; no second
> power cycle as recovery.

If approval is absent or narrower, stop after preflight.

## Phase A sequence

### 1. Arm cold, V1 off

```sh
cd /Users/sehrawe/Downloads/vista-g3 || exit 1
# (reuse vista_shell + VISTA_T from the preflight block)
vista_shell '
  set -C; umask 077
  test ! -e /data/start_lv_dump || exit 15
  test -d /blackbox/liveview_dump || mkdir /blackbox/liveview_dump || exit 30
  : > /data/start_lv_dump || exit 33
  test "$(stat -c %s /data/start_lv_dump)" = 0 || exit 35
  sync
' || { echo "arm failed"; exit 1; }
```

Power-cycle the Vista normally (marker persists). Keep the V1 **off**.

### 2. Confirm the branch is armed

After the Vista re-enumerates on ADB (reacquire `VISTA_T`; validated volatile
ADB-enable only if the transport reverted):

```sh
vista_shell '
  set -- $(pidof dji_shuttle); test "$#" = 1 || exit 45
  OPEN=0
  for fd in /proc/$1/fd/*; do
    case "$(readlink "$fd" 2>/dev/null)" in /dev/dmi_liveview_store) OPEN=1;; esac
  done
  test "$OPEN" = 1 || { echo "branch not armed"; exit 46; }
  echo armed=1
' || { echo "branch did not arm — stop; this is a finding (task-203/construction gate, not SPS)"; exit 1; }
```

If it did not arm, **stop** — that is a different gate and forcing it is out of scope.

### 3a. Trigger #1 — wait for a periodic SPS (V1 still off)

```sh
for i in $(seq 1 24); do
  vista_shell 'stat -c "%s %Y" /blackbox/liveview_dump/uav_liveview_dump_*.h264 2>/dev/null'
  sleep 5
done   # ~120 s
```

Any size climbing past 0 here = a periodic SPS exists; the tee is validated. Skip to step 4.

### 3b. Trigger #2 — V1 join (only if 3a stayed 0)

Power the **V1 on**. Let it link normally. Watch another ~60 s:

```sh
for i in $(seq 1 12); do
  vista_shell 'stat -c "%s %Y" /blackbox/liveview_dump/uav_liveview_dump_*.h264 2>/dev/null'
  sleep 5
done
```

Growth now = a V1 join does emit a post-arm SPS. Still 0 after both triggers with
stable V1 video = clean negative.

### 4. Stop, pull, verify, clean

Remove **only** the marker (stock stop → command 105), wait for the dump fd to
close, then pull + checksum + delete exactly, then the empty-namespace/empty-dir
checks. Reuse the Dec-11 runbook's stop/pull/clean blocks verbatim
(`research/dmi_video_paths_static.md`, "Reacquire, stop, and bound the output"
through "clean exactly"), changing only the host destination to
`tx-known-plaintext/runs/<run-id>/`. A type-7 (SPS) NAL in the first 4 MiB of the
pulled file = positive; a zero file = valid negative.

## Phase B (only after a positive Phase A)

Repeat a single link session in which you simultaneously:
* run Phase A to capture the plaintext dump,
* capture G3 Sparrow2 IQ → decode to protected records (`g3_iq_capture_runbook.md`),
* capture the session key + 16-byte IV base on the V1 (`qwen/extract_keys.sh`).

Then run the decisive match offline, preferring **several** records:

```sh
python3 -I tx-known-plaintext/kp_match.py \
  --key <session key file> --iv <16-byte IV base file> \
  --records work/<session>/verified-payloads \
  --ref tx-known-plaintext/runs/<run-id>/uav_liveview_dump_0.h264
```

`VERIFIED`/`VERIFIED-EXACT` across multiple records of differing seq and length =
the transform (key, IV base, seq→counter mapping, counter advance, span) is proven.

## Stop conditions

Stop without a workaround on: identity/process/node mismatch; pre-existing marker
or dump; < 512 MiB free; branch failed to arm (step 2); symlink/path collision;
unexpected reboot/USB target; any need for an encoder/radio/pairing/service
change; dump fd not closing within 10 s after marker removal; a file > 1 GiB; any
checksum/size mismatch on pull. Preserve evidence, do not power-cycle again as
recovery, and do not substitute a signal, service restart, or test binary. A
confirmed-arm run that stays 0 after both triggers with stable video is a clean
negative — report it; do not escalate to encoder/radio changes.
