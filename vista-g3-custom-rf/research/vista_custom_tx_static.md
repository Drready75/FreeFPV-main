# Vista custom-transmit static feasibility

## Evidence boundary

This note combines offline analysis of local Pigeon CP/CEVA images with the
bounded owned-device checks identified explicitly below. The static work wrote
no register and transmitted no custom RF. The restoration checks rewrote only
byte-identical stock CP images and returned the Vista/V1 link to stock service.

Reproduce the A32 anchors with:

```sh
PYTHONPATH=.:lab /Users/sehrawe/Downloads/vista-g3/.venv/bin/python \
  tools/verify_vista_custom_tx.py \
  /Users/sehrawe/Downloads/vista-g3/work/fw/cp_RTOS.bin
```

Pigeon and Sparrow2 addresses or task identifiers are never transferred between
products. Every address below belongs to the specific Vista/Pigeon image being
analyzed.

## Exact installed Vista CP image

The installed Vista (`pigeon_wm150_tiny`, build increment 1129) has two
byte-identical 48 MiB CP partitions. The preserved identities are:

```text
full cp/cp_2 partition SHA-256
  8d07e63c1be3c237e99753d7f22507dfd3f8edc0038a02b72eed014c50d286a4
IM*H prefix, 3,740,800 bytes
  b5391d9768dd7909da3771ec3e78dc568d2a31dd5b597c45d0368e2201dc8ae3
RTOS, 1,815,448 bytes, load 0x10020000
  a72090b106b95912f2c63cbda27efe31abf4a8685a17d9da94041a13cad5453b
```

The exact IM*H header signature verifies with the known public
`PRAK-2017-08` key. The encrypted chunks decrypt with `TBIE-2018-07`, and both
encrypted and plaintext checksums pass. An unchanged unpack/repack is
deterministic: the rebuilt 512-byte header and encrypted payload are byte-exact,
the signer leaves a zero 256-byte signature because the available PRAK key is
public-only, and restoring the original signature reproduces the original IM*H
SHA-256 exactly.

A changed image was written to each CP partition separately, and the stock
`modem_info.sh reboot` path returned CP to normal UAV mode in both cases. That
warm reset retains the already-loaded CP image in RAM. It does not test the
partition contents or image authentication.

A subsequent cold Vista restart with a changed active `cp` image returned CP to
normal mode and the V1 link reacquired, but instrumented hooks in that changed
image never executed. The same result occurred with changed `cp_2`. The only
consistent explanation is that the boot chain authenticated the modified image,
rejected it, and ran the byte-identical stock image from the redundant slot.
This matches the explicit authentication, SHA-256 and plaintext-checksum paths
in the supplied Pigeon bootloader.

Therefore modified CP images are **not deployable** through the current path.
The public PRAK key cannot create a valid signature, and no RAM loader or AP→CP
runtime alias has been proven. Do not write another functional CP patch until a
boot-accepted signing path or a separately proven RAM loader exists. No
bootloader modification is authorized by this work.

The exact installed RTOS preserves the older media-task semantics but at
remapped addresses:

```text
MAC_MEDIA_TX descriptor       file 0x001635f0
MAC_MEDIA_TX entry            0x1002d170
MAC task ID                   0x50
message type                  0x2004
pool-object allocator         0x1017a2e0
pool-object release           0x1017a368
media-node/fragment cleanup   0x1007a098
message allocator             0x1017aa44
ownership-transferring send   0x1017afb4
stock topology-aware router   0x1005cb70
stock logical destination     0x93
fragment stage                0x100a9398
fragment commits              0x100a956c, 0x100a96d4
media ring submit             0x1008b4bc
power-delta builder           0x10041b4c
factory control branches      0x10042994, 0x1004251c
```

The task ID remains `0x50`, the media-node and fragment field offsets remain
identical, and the total-length limit remains `0x000fffe0`. Stock builders
allocate a `0x24`-byte node and `0x2c`-byte fragment through `0x1017a2e0`.
`0x1007a098` walks `fragment +0x28`, frees every fragment header through
`0x1017a368`, then frees the node. It does not free the source pointer at
`fragment +0x10`; the source owner must keep those bytes valid until task
consumption. Actual type-`0x2004` producers call the stock router with logical
destination `0x93`. The router, rather than the producer, resolves the path to
MAC task `0x50`; passing `0x50` directly would not reproduce the stock topology
contract.

The exact verifier checks the full RTOS hash before checking these anchors:

```sh
PYTHONPATH=.:lab /Users/sehrawe/Downloads/vista-g3/.venv/bin/python \
  tools/verify_vista_installed_cp.py \
  work/vista-stock-cp-20261211T041542Z/key-check/TBIE-2018-07/cp_RTOS.bin
```

### Volatile diagnostic-path negative

The exact RTOS contains `P_DIAG_HLC_ACCESS_MEMORY_REQ`,
`RRC_ACCESS_MEMORY_REQ` and `dj_hlc_access_memory_write_proc` diagnostics. Their
names suggest arbitrary memory access, but their handlers do not provide a
bounded CP code-patch primitive. Both dispatch only structured message IDs
`5..10` through `0x1004f5fc` and `0x1004fc4c`; those functions read or update
specific radio state fields. They do not accept an arbitrary runtime address.
This path is excluded from the volatile-patch plan. No live diagnostic request
was sent while establishing this result.

## Older analysis image (superseded addresses)

The remainder of this section describes RTOS SHA-256
`500084bc3e4ab7e86d9ada084bfabd9a6eb3d55369bb23205dd798e004f3dd97`.
Its addresses must not be used on the installed RTOS. The A32 image is loaded at
`0x10020000`. Its task descriptor at file offset `0x161f38` identifies:

```text
name      MAC_MEDIA_TX
entry     0x1002d0ec
stack     0x800
config    0x00190004
task ID   0x50
```

The task receives one RTOS message at a time and accepts visible message type
`0x2004`. It takes the media-node pointer from message `+0x18`.

The generic RTOS allocator and send contracts are also closed in this build:

```text
0x10179354(pool=1, visible_size, visible_type) -> visible object pointer
0x101798c4(&visible_object_pointer, destination_task_id) -> ownership transfer
```

`0x101798c4` clears the caller's pointer, validates destination ID 0x50 against
the runtime task table, writes destination 0x50 into the hidden allocator
header, appends the hidden node to that task's queue, and increments the queue
count. Existing platform-test functions at `0x101741c8`, `0x10174388`, and
`0x10174488` independently demonstrate allocation followed by
`0x101798c4(&message, 0x50)` for MAC test message types. This verifies the queue
API and ownership transfer, but those test types are not media type `0x2004`.

Stock code normally routes messages through `0x1005ca34(&message, destination)`.
When its topology flag is zero it delegates directly to `0x101798c4`; other
modes rewrite or forward selected message types through DMI paths. A future
synthetic-media experiment must use this stock router unless the live topology
is independently proven to be the direct case. Calling the raw queue primitive
unconditionally could bypass required cross-core routing.

The accepted media node has the behaviorally established fields:

```text
node +0x04  first fragment
node +0x08  u16 frame/sequence field used in diagnostics
node +0x0c  total byte length, required to be <= 0x000fffe0
node +0x10  stream/media class
```

The stream/media class is mapped as:

```text
1 -> 0
2 -> 1
6 -> 2
7 -> 3
8 -> 4
```

The fragment chain used by this build contains:

```text
fragment +0x10  source pointer or source handle
fragment +0x18  fragment byte length
fragment +0x28  next fragment
```

For every fragment, `MAC_MEDIA_TX` builds a three-word local descriptor from
the source field, a running byte cursor, and the fragment length, then calls
`0x100a91f0(1, 5, &descriptor)`. It commits groups through `0x100a93c4` and
`0x100a952c`. After all fragments are committed it calls:

```text
0x1008b384(total_length - 8, mapped_stream_class)
```

`0x1008b384` stores the length/value and class in a 32-entry ring and signals
the ring's consumer. The task then releases the original media node and RTOS
message.

This is the strongest current candidate for injecting clear access-unit bytes
while preserving Vista's stock Pigeon packetization, FEC, modulation, RF power
control, and range behavior. It is not a raw-IQ/custom-waveform interface, and
G3 would still require a Pigeon-compatible receiver.

## Existing TX coding pipeline

The Vista CEVA images prove a complete stock transmit coding chain exists:

```text
X164 diagnostics:
  DdTxDfeConfigSubframe
  DdTxDfeWriteDpdTab
  DdTxDfeWriteCosTab
  DdTxDfeWriteSincTab
  DdTxDfeConfigDpd
  DdTxBrpOneTbComputeCbInfo
  DdTxBrpCalcPara
  DdTxBrpDescCfg
  DdTxBrpCfg
  DdTxBrpRegCfg
  DdTxBrp timeout/completion/descriptor diagnostics

X451 diagnostics:
  DdTxBrpOneTbComputeCbInfo
  DdTxBrpCalcPara
  DdTxBrpDescCfg
  DdTxBrpCfg
  DdTxBrpRegCfg
  SRC tx mode error
```

The BRP messages are type-2 data strings, not decoded executable references.
No local CEVA instruction decoder has yet established the BRP descriptor layout,
TXDFE source buffer, raw-symbol/IQ buffer, one-shot trigger, or completion IRQ.
Therefore a raw CRB1 waveform cannot yet be submitted safely.

## Public NACO power-profile clue

The public [`D3VL/wtfos-auto-naco`](https://github.com/D3VL/wtfos-auto-naco)
package shows that the common 1200 mW unlock is a stock control-plane profile
change, not raw TXDFE programming:

```text
Goggles: setprop persist.dji.sdr.power_level 6
Air side: dji_mb_ctrl ... command 0x63 payload 0x5553 ("US")
```

The package saves and restores the original property/country value. This
explains why the SD-card `naco_pwr`/`pwr_2` procedure persists in the goggles and
then affects linked air units. It does not reveal conducted RF power, EIRP, or
the units of the CP signed power-delta message.

For the proposed test, the operator has selected stock power level 1 and
identifies it as 25 mW. The experiment records that as
`nominal-25mW-unverified`; it should use that stock profile when the stock
Pigeon transmit chain remains in control. Do not apply profile 6 or the 1200 mW
unlock. If raw TXDFE injection bypasses the stock profile path, this mechanism
provides no power guarantee.

Public-source content in this section is paraphrased for licensing compliance.

## Power-control path

Function `0x1005f9f4` updates the current TX power delta for one radio instance.
It compares a desired/base value, stores a signed delta in per-instance state,
and calls `0x10041a70(instance, signed_delta, 1)`.

`0x10041a70` allocates a 28-byte L1 control message and writes:

```text
message +0x08  u16 wire/message length = 0x1c
message +0x10  command/type = 0x0b
message +0x18  signed requested delta relative to a baseline
message +0x1a  mode/enable value supplied by the caller
```

It then sends the message through the stock CP-to-L1 control path at
`0x1005c02c`.

The units and calibration of the signed delta are not established. It must not
be interpreted as dBm, milliwatts, conducted power, or EIRP. The operator's
25 mW ceiling cannot be mapped to this field without a calibrated measurement.

## Factory forced-transmit control

The CP includes an AMT/EU factory request with fields logged as:

```text
test, area_id, daa_flag, force_tx, dl_mcs, ul_mcs, dl_freq, dl_bw
```

The corresponding handler is the `0x060c` branch of `0x10034b30`, starting at
`0x10035120`. It consumes those fields from payload offsets `+0x20..+0x2e`,
changes radio/MCS/frequency/bandwidth state, and selects between L1 control
functions `0x10042440` and `0x100428b8` based on `force_tx`.

`0x100428b8` emits L1 control message type `0x2b` with a one-valued field at
message `+0x18`; `0x10042440` emits type `0x28`. The complete start/stop
semantics, timeout behavior, and rollback are not statically closed. The
factory request is therefore not an acceptable test interface yet.

## Live owned-device feasibility checks

With the owned Vista (`pigeon_wm150_tiny`, build increment 1129) linked to the
owned V1 goggles (`pigeon_wm150_gls`, build increment 997), read-only telemetry
showed the normal clean stock link:

```text
sync 1
DlFreq 2584
DlBw 5
DlMCS 22
DlTpt about 37-39
non-rising dschErr 0
```

The goggles property `persist.dji.sdr.power_level` remained `6` while the
operator selected level 1 in the UI. This supports treating the property as an
unlocked maximum/profile capability rather than proof of the active conducted
power. The test setting remains `nominal-25mW-unverified`.

Three bounded probes were completed and restored:

1. **Exact CP address read:** `/dev/mem` read of runtime `0x1002d0ec` returned 16
   zero bytes instead of the verified `MAC_MEDIA_TX` instructions. The AP cannot
   use that runtime address as a direct CP alias. No wider memory scan was
   performed. A volatile `/dev/mem` CP hook is excluded until an independently
   proven alias exists.
2. **Stock liveview side branch:** a cold-boot `/data/start_lv_dump` arm created
   only a zero-byte stock output and never produced H.264 while the RF link
   remained healthy. The marker was removed and stock services remained
   running. This reproduces the known unresolved SPS/start gate.
3. **Passive V1 tap:** the bounded tap could not acquire
   `/dev/dmi_media_control` while `dji_glasses` owned it and produced zero AUs.
   It exited on timeout and its temporary binary was removed. No display service
   was stopped.

After cleanup, both stock services and the V1 display service were running,
all temporary helper paths were absent, and the normal RF link remained at
`sync=1` with `dschErr=0`.

### Stock backup and restoration proof

Both exact 48 MiB CP partitions were captured, hashed and preserved read-only.
`cp` and `cp_2` are byte-identical. The restore tool gates on the exact Vista
product, partition size, named partition and host/staged/post-write hashes, and
requires `RESTORE_VISTA_CP=YES` for a write.

A byte-identical no-op restore was completed first on redundant `cp_2`, then on
active `cp`. Both post-write hashes matched the preserved stock hash. The stock
modem reboot completed, CP returned in UAV mode, and the V1 link recovered to
`sync=1` with `dschErr=0`. No modified CP image has been written.

## Readiness decision

### Stock-Pigeon clear-payload experiment

Potentially feasible after closing:

1. A boot-accepted signing path or a separately proven bounded RAM loader.
   The tested warm modem reset retains CP RAM; a cold boot rejects changed CP
   partitions and falls back to the redundant stock image.
2. A safe bounded caller for visible type `0x2004` using the verified object
   and message allocators plus stock router destination `0x93`, with cleanup on
   every pre-transfer failure path.
3. A source-buffer lifetime strategy that keeps `fragment +0x10` valid until
   asynchronous task consumption; node cleanup deliberately does not free it.
4. Maximum accepted node/AU length and required leading media bytes.
5. Confirmation that injected bytes remain unmodified or identifying the stock
   media packet header that must precede Annex-B data.
6. A receive-side oracle on V1 goggles before involving G3.

This path is more likely to preserve stock range than a new waveform.

### Raw custom-waveform experiment

Not ready. Missing:

1. CEVA executable decoding or another exact source for TX BRP/TXDFE descriptors.
2. Raw-symbol or raw-IQ source-buffer address and sample format.
3. One-shot trigger and completion acknowledgement.
4. Verified immediate disable and watchdog path.
5. Calibrated mapping to the operator-requested 25 mW ceiling.

## First permissible hardware milestone

The first eventual hardware test remains one bounded stock-path or raw-path
beacon, depending on which contract closes first. It must have a fixed sample or
packet count, a fixed timeout, an independent stop path, and verified stock
restoration. Continuous video transmission is not the first milestone.
