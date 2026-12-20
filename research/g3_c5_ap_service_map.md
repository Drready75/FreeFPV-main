# C5 queue-to-USB service map: verified boundaries

**The CP publishes a descriptor and can send a separate notification with the queue ID. The AP consumer and its connection to endpoint `0x84` remain unknown.**

## Firmware identity

The G3 reports `e3t_zv902`, Android build `38460`. The [firmware manifest](g3_sparrow2_firmware_pull.md#identity-and-active-profile) identifies firmware `01.00.1600`, DJI build `10.00.67.17`, and profile `za530_pro`. The active `ap.img` and `ipc.bin` have the same inodes and SHA-256 values as their respective profile files. The AP container SHA-256 is `58b074006d34cfe9f5a0d86f7972df9c4f6783adee333b2c9172d6f61011cea6`. It declares one `BLLK` of 316,716 unpadded bytes with additive checksum `0xbc2e9631`. No local AP disassembly or executable has a verified match to that payload.

The [stock boot log](../dumps/g3-20261209-181836/dmesg.txt#L1462-L1500) records successful IPC and AP upload, then USB enumeration as DJI C5 `2ca3:1020`. It contains neither AP instructions nor a test of modified AP code. CP instruction addresses below refer to the repeatable loaded image. Its additive checksum differs from the signed CP header.

The [OpenDJI profile comparison](https://github.com/LAP87/OpenDJI/blob/1ec4512d08a7d8106c0e808e6ef153383881be50/findings/sdr/g3-1400-vs-1600-sparrow2-parity.md#L30-L52) gives the same AP chunk length, date, and additive checksum for `za530_pro` on fw1400. The same-size `za530_lite` has checksum `0xc529992d`. The fw1300 Pro image has checksum `0x25c39273`. This makes fw1400 Pro a candidate for code comparison. The additive checksum is not a cryptographic comparison of the AP instructions. The often-cited `usb0video3` device name comes from an [N3 inventory](https://github.com/LAP87/OpenDJI/blob/74b72939a3b65be80963e3fa4c725d8b82a86088/findings/sdr/sparrow2-architecture.md#L67-L76).

## Buffer and notification paths

The operator reported **O4 Air Unit Pro** in the G3 menu before the switch. The [G3 baseline](../work/g3-transmitter-profile-nhv0hqne/o4-pro-before.json) matched all six top-level firmware and IPC files to `za530_pro`. The [stock profile marker](../work/g3-transmitter-profile-nhv0hqne/ipc-profiles-before.json) also read `za530_pro`.

The [stock configuration](../dumps/g3-20261209-181836/files/system/etc/dji.json#L2594-L2615) maps numeric product types to firmware folders. The [module headers](../work/g3-transmitter-profile-nhv0hqne/image-headers-before.json) for `za530_lite` and `za530_pro` declare different AP and CP checksums. Their `ipc.bin` files match byte for byte.

The [firmware package inventory](../ref/dji-firmware-tools/tests/test_dji_imah_fwsig_rebin1.py#L924-L925) identifies `wm1695` as the DJI O3 Air Unit. The G3 configuration assigns product type 80 to this folder. Its CP header declares 428,008 bytes of `BLLK` and 1,684 bytes of `CP2`. The Pro header gives 451,728 and 56,900 bytes for the same chunks.

The installed O3 table still has 25 rows. Queue 4 has 128 descriptors of 32 bytes in both tables. The O3 queue-5 row has kind 4, count 0, and size 0. The Pro queue-5 row has kind 1, count 128, and size 32.

The [December 9 notes](findings.md#L134-L139) identify `wm1695` as active on this G3 during an earlier test. The [top-level inventory](../dumps/g3-20261209-181836/firmware.txt#L61-L73) matches the [O3 folder](../dumps/g3-20261209-181836/firmware.txt#L191-L201) in file sizes and link counts. It gives 430,368 bytes for `cp.img`, versus 509,312 for O4 Pro. The archive does not tie a specific O3 menu press to a modem restart or identify an O3 media service.

### Physical switch from O4 Air Unit Pro to O3 Air Unit

After the operator selected **DJI O3 Air Unit**, the [active profile](../work/g3-transmitter-profile-nhv0hqne/o3-after.json) changed to `wm1695`. All six boot files matched the O3 folder by SHA-256 and inode. The [boot log](../work/g3-transmitter-profile-nhv0hqne/o3-switch-events.json) shows a C5 disconnect and successful IPC, CP, and AP uploads. C5 returned on the same port as USB device 4. Its previous device number was 3.

Interface 3 still exposes bulk IN `0x84` and OUT `0x04` with 1,024-byte packets. Only interface 0 changed in the 412-byte USB descriptor set. Its string index changed from 8 to 5, and the same two endpoints appear in reverse order. The primary and secondary Android liveview graph files kept their hashes. The modem agent and media server kept their process IDs.

The [active IPC comparison](../work/g3-transmitter-profile-nhv0hqne/o3-queue-comparison.json) found six changed rows out of 25. Queues 0 and 4 kept identical rows. The new queue-5 row does not describe the Pro ring of 128 descriptors. No observation in this switch identifies which O3 service supplies video to `0x84` or processes a Vista camera record. The check used only configuration, descriptors, and boot events.

### O4 Pro queue ownership

The instruction addresses and service assignments in the table below apply to `za530_pro`. The O3 profile has different CP and AP images.

| Transition | Build-specific evidence | Buffer or ownership result |
|---|---|---|
| AP → CP loan | Profile queue 0, AP `0x00` → CP `0x20`, 128 entries × 32 bytes. CP `0x2324c` obtains one descriptor. | The CP translates its base and uses `base + offset`. A runtime loan supplies the actual address. The static profile contains no live payload pointer. |
| CP → AP publication | CP service 0 → queue 4; service 1 → queue 5. `0x227be` sets the valid length. `0x2cb9c` copies one descriptor and `0x2cba6` advances the write count. | The CP returns a reference to the loaned buffer. It does not copy the payload into the 32-byte queue entry. A separate software branch copies fragments in order; the physical job output remains unmeasured. |
| CP → mailbox notification | After publication, `0x2cbb6` passes the queue ID to `0x1bacc` if notifications are enabled. `0x1bada` puts the mailbox record's tag in word 0 and the queue ID in word 1. `0x1ba1c` transfers four words. | The two profile rows have the same notification configuration (`06 00 02 01`). The queue ID distinguishes the notices. Neither identified word supplies the payload address or valid length. |
| Mailbox → AP consumer | The CP's reciprocal receiver matches the tag at `0x1b9f4`. Its registered callback at `0x1b8a0` indexes a queue by word 1 and signals a waiter if present. | This is CP code. The AP callback, task that wakes, queue-read call, and buffer-release call are unknown. |
| AP consumer → media service → USB writer | No matched AP call site. | Copy, reference, transform, session ownership, writer arguments, and endpoint-completion lifetime are all unresolved. |
| USB device → Android reader | C5 configuration 1, interface 3, alternate 0, bulk IN `0x84`. The [stock host trace](g3_wlvdec_input_contract.md#4-who-fills-the-compressed-slot) reaches `libusb_bulk_transfer_ion`. | The host receives into its own slot and uses the actual transfer count. Its read call does not identify the AP write call. |

### Which side allocates the queue storage?

The [initialization replay](../work/g3-stock-media-elf-zcmywomx/cp-descriptor-storage.json) ran the CP instructions with the stock IPC profile and a private allocator. For queue 0, CP allocates a 44-byte control object at call `0x1b750` and publishes its pointer at `0x1b760`. The open path calls `0x10bc` at `0x58c8` for `128 × 32 = 4,096` bytes and saves the result at control `+0x28`. This is storage for loan **descriptors**. It does not allocate the media bytes that a loan references.

For queues 4 and 5 the CP reads the control pointer supplied through the profile row. With the archived zero pointer, open returned null for both. With separate test peer controls present, `0x1d31e → 0x7060` attached each one and set the CP-ready flag. Neither attach requested descriptor storage from the CP allocator. This identifies the peer-owned side of the queue contract. It does not identify the AP allocator function, media task, or release callback.

### What reaches the host USB request?

The [host ION trace](../work/g3-stock-media-elf-zcmywomx/host-urb-input.json) uses the device-matched `/system/lib64/libusb.so` on Android build `38460`. Its SHA-256 is `4c9fc67ab1304026d2f720c2665c7d7fb4b35dc85e3e45e2e322e18661b23b37`. The framework obtains the host slot's HAL physical address at `0x10329c`. It adds the accumulated byte offset before it calls `libusb_bulk_transfer_ion`. These addresses belong to the host. USB does not carry the peer's buffer pointer in the bulk-transfer descriptor.

In `libusb.so`, the ION entry at `0xcac0` selects the bulk transfer and memory mode 1. The Linux USB backend builds one or more USB request blocks (URBs). Each carries the discovered endpoint, the host buffer address plus the chunk displacement, and the requested chunk length (`0x1078c–0x10800`). The ION branch submits that metadata at `0x108f4`. Depending on kernel capabilities, one framework read can span more than one URB.

The backend adds each actual bulk length at `0x10dfc–0x10e08`. Completion copies the total to the caller and releases the transfer object. Even a timeout can return a positive byte count through the framework if the transfer delivered bytes (`0x478fc–0x47968`). Neither a short read nor the host's 1 MiB request bounds one C5 media record. No USB request or frame transfer was necessary for this static trace.

On success, the last URB takes `0x11068 → 0x113fc`. The backend frees its URB array at `0x11400`. The callback at `0xc660` sets the completion flag. The synchronous caller copies the count at `0xca28–0xca2c` and frees the transfer object at `0xca7c`. This path retains the caller's HAL slot. The framework can use the same slot for the next part of a compressed unit.

### Can the USB descriptors identify the AP service?

Only interfaces 0 and 3 have `iInterface=8` in the [412-byte G3 descriptor](../work/g3-stock-media-elf-zcmywomx/c5-usb-descriptors.bin). Both list bulk IN first. The [primary graph](../work/g3-stock-media-elf-zcmywomx/latency_first_lvpipe.json) selects port 0, interface 3, IN `0x84`. The [secondary graph](../work/g3-wlm-readonly-20261210T233238Z/secondary_liveview_pipe.json#L12-L26) selects port 1, interface 0, IN `0x81`. Neither the shared string index nor the port number identifies a CP queue.

The [WLM control route](../dumps/g3-20261209-181836/files/system/etc/dji.json#L2316-L2319) sends messages for `vt_gnd:0` to `glass:1`. The [system route](../dumps/g3-20261209-181836/files/system/etc/dji.json#L1458-L1460) specifies interface 4 and `0x85/0x05`, with `status:0` and USB auto-switch. This configuration supplies no device-side writer for `0x84`.

## Profile metadata check

The 80-byte vendor [`share_info.bin`](../work/g3-sparrow2-fw1600-za530_pro-20261210T183728Z/share_info.bin) has SHA-256 `15b4f6d6b296a86d11fd906db0e6147a093d20349a5708b46affc785b020400f`. Its `SDRH` section 6 contains 32 bytes at file offset `0x20` and starts with `SBHJ`. It has no service names or identifiable queue-to-endpoint table. The [stock boot configuration](../dumps/g3-20261209-181836/files/system/etc/dji.json#L2567-L2578) selects a separate provisioned path for this module. The vendor template does not establish the contents of that provisioned file.

## Missing evidence

The smallest useful artifact is a `za530_pro` registration or callback that relates a queue-4 or queue-5 reader to the interface-3 IN writer. If another table assigns the writer handle to `0x84`, its entry is also necessary. A stock listing or a symbolized trace from this build can supply the same evidence.

The returned buffer base, offset, and valid length identify the range to compare with the writer's pointer and length. If they differ, the calls between the read and write must account for the new buffer and its lifetime. A claim about Vista media also requires evidence that the same record and its bound session reach the transform. The boot sequence alone cannot supply that evidence.

```sh
PYTHONPATH=. .venv/bin/python tools/verify_g3_cp_loaded.py \
  --ipc work/g3-sparrow2-fw1600-za530_pro-20261210T183728Z/ipc.bin
PYTHONPATH=. .venv/bin/python tools/verify_g3_stock_liveview.py \
  work/g3-stock-media-elf-zcmywomx --usb-library work/g3-stock-media-elf-zcmywomx/libusb.so
```
