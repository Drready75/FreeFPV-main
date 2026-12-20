# Goggles 3: stock wireless video decoder input

**The traced G3 path takes an Annex-B AVC or HEVC stream. It does not take a protected Vista channel-1 record as decoder input.** This conclusion applies to the identified work mode on firmware `01.00.1600`. It does not exclude another hardware mode or an upstream media-session service.

The G3 supplied regular ELF files and two JSON configuration files over USB. The device and host hashes matched. All instruction addresses below are virtual addresses in the named ELF. The [full instruction listings, direct callers, and relocation slots](../work/g3-stock-media-elf-zcmywomx/decoder-disassembly.json) cover the local files in the [verifier](../tools/verify_g3_stock_liveview.py). Static references cannot enumerate arbitrary calls from other modules at runtime.

## 1. `wl_codec_vdec_recv`: one channel, two different buffers

`0x50128` in `libwl_codec.so` is a relocated **operations-table slot**. It points to `wl_codec_vdec_recv` at `0x2106c`. The function ends at `0x2212c` (exclusive): 1,072 AArch64 instructions.

At entry, `x0` is the wireless channel context. `x1` points to a descriptor `D`. The function obtains codec-private state from `[x0+8]`.

| Confirmed dispatch | Arguments immediately before the call | What the call supplies |
|---|---|---|
| OMX `processBuffer` and requeue, `libOmxWlVdecSource.so:0x9f68`, `0xa1b0` | `x0` = channel handle, `x1` = stack descriptor, `w2` = 1,000 | Type 0 at `D+0x0c`. `D+0x50` points to an empty output frame buffer. The byte pointer and valid length are zero. |
| `duss_wl_recv`, `libduml_frwk.so:0xd7fb8–0xd7fd0` | `x0` = dereferenced channel handle, `x1` = the same descriptor, `w2` unchanged | Tail-dispatch through `[[x0+0x40]+0x10]`. For the VDEC channel, `wl_codec_vdec_create` installed the table at `0x50118`. |
| `WL_strm_to_vdec_task`, `libduml_frwk.so:0x104d8c–0x104d98` | `x0` = saved channel context, `x1` = prepared descriptor, `w2` = worker timing value | Type 1. `D+0` = mapped compressed bytes, `D+8` = valid byte count, `D+0x50` = stream-buffer object. The worker obtains the count from that object's `+0x40` field. |

The stream worker calls a different pointer. The code at `0x100914–0x100928` saves `wl_codec_vdec_recv_api` and the channel context together. The veneer at `libwl_codec.so:0x23208` branches to the PLT entry at `0x3ee8`, which resolves to `wl_codec_vdec_recv`. The third argument is not a byte count or a cryptographic session handle.

The generic `mb_wl_channel_recv` also calls `duss_wl_recv` at `0x9efa8`. The available code does not bind that site to VDEC.

**Stream format.** `WL_prot_recv_task` receives directly into a slot at its current write offset. At the start of a new unit it checks for `00 00 01` or `00 00 00 01`. Its normal completion path recognizes a terminal AVC or HEVC access-unit delimiter and publishes the accumulated length.

The [stock predicate test](../work/g3-stock-media-elf-zcmywomx/stock-prefix-check.json) recognized both reference forms. Verified Vista record 44774 matched neither the initial prefix nor the terminal delimiter. This test did not alter the record or render video.

USB mode posts the ready semaphore without a content transform on this path. In WLM mode, `libduml_frwk.so:0x103e3c` first calls `wl_update_moduleinfo` with the slot and its valid length. `libduml_util.so:0x4a5b4` implements that call. It locates on-demand-I SEI and updates module and time fields. At this call site the optional time-conversion callback is null.

The consumer then parses SEI and, conditionally, SPS. The codec can adjust the retained offset and length. None of these operations demonstrates decryption of Vista media.

## 2. `vdec_decode`: from a typed buffer pair to `DecDecode`

`duss_hal_vdec_decstrm` at `libduml_vcodec.so:0x748c` calls device operation `+0x50` at `0x74ec`. Device registration installed `vdec_decode` in that slot. Its relocated pointer is at `0x5f7e8`.

The full body spans `[0x3aa18, 0x3b2e0)`. The inspected ELFs contain no immediate call to that body. The identified call is indirect: `x0` is the registered device and `x1` points to the pair.

| `libwl_codec.so` call site | Pair | Decoder operation |
|---|---|---|
| `0x219e0` | `{frame_buffer, NULL}` | Register or return an output picture. This can reach `DecPictureConsumed` at `0x3ad90`. |
| `0x21ecc` | `{NULL, stream_buffer}` | Map compressed input and call `DecDecode` at `0x3aff4`. |

The HAL checks each pointer separately. For a stream object `S`, `S+0x20` holds a HAL memory handle. `S+0x3c` and `S+0x44` are signed byte displacements. The HAL adds their sum to the mapped and bus addresses. `S+0x40` contains the valid compressed length. The allocation size comes from the memory service.

The local vendor descriptor is `0x38` bytes. Offset `+0` holds the mapped base, `+8` the adjusted bus address, and `+0x10/+0x14` the rounded and original allocation sizes. `+0x20/+0x28` hold adjusted CPU pointers. `+0x30` holds the valid length.

The final call receives the instance from `DecInit` and this descriptor. It does not forward the wireless channel object as a cipher session. This is the verified boundary of the imported vendor decoder, not a claim about all of its internal capabilities.

## 3. `dji_media_server`: startup selects a factory

| PLT entry | Resolved symbol | Direct `B`/`BL` sites in the server | Role in the loader |
|---|---|---:|---|
| `0x9968` | `dlopen` | 6 | `0x1a010`: opens the selected library with flag 2. |
| `0x9668` | `duss_log_gen_head` | 358 | `0x1a040`: prepares a log header. |
| `0x9678` | `duss_log_print` | 341 | `0x1a064`: logs the library and handle. |
| `0x9978` | `dlsym` | 7 | `0x1a070`: resolves the selected factory name. |

All four stubs use `ADRP/LDR/ADD/BR` through their PLT relocation. The inventory lists **every local immediate caller address** and the instructions before each call.

`main:0xaedc` reaches service startup. The call chain continues through `0x10b8c` and `0xf7dc` into work-mode initialization. `supportLiveview()` at `0x17ca4` gates creation of mode 1. The stock default file sets `modes.liveview.supportable` to `true`. The mode maps to `libWorkModeLiveview.so` and `createWorkModeLiveview`. Other supported modes use the same loader with different names.

`0x1828c` is the only direct caller of the local loader at `0x19fd4`. It passes the library name, symbol name, a reference to `shared_ptr<MsPublicResource>`, and an output location for the library handle. At `0x1a080`, `x8` holds the result of `dlsym` and `x0` holds the public-resource reference. The exported factory allocates the liveview work-mode object and calls its constructor.

**Service startup and the liveview support flag select this call. No RF packet, frame event, or media key selects it.**

The constructor references `/system/etc/latency_first_lvpipe.json` at `0x1671c–0x16720`. Its source node is `OMX.dji.video_reader.wlvdec`, USB interface 3, default `input_fmt=h265`. Its output is 1920×1080 YUV420SP. The component also parses `h264`. The work-mode module uses the name *Pigeon* in liveview diagnostics. Neither fact identifies the Vista radio protocol or session.

### Android media-service Binder contract (build 38460)

**The identified Binder calls control the media service. None supplies a Pigeon record and its session to a consumer.** `dji_media_server` constructs the service at `0xcb2c` and calls `start()` at `0xcbb8`. `MediaBinderService::start()` registers `media_binder` with the Android service manager at `0x13f2c`.

The local SHA-256 values match the supplied libraries:

| ELF | SHA-256 |
|---|---|
| [`libmediabinder.so`](../work/g3-stock-media-elf-zcmywomx/libmediabinder.so) | `9f4fcc66da912b35a016331d31c8e1afa5b4a3d0f92f8e6d1ea9b9ec4a93d137` |
| [`libcmediabinder.so`](../work/g3-stock-media-elf-zcmywomx/libcmediabinder.so) | `2fdc3921a50871805b37686550703225018f1e2d54a8f01348e8b30d47180376` |

`BnMediaBinderService::onTransact` dispatches 29 operations (`libmediabinder.so:0x20758–0x20778`). The server method table at `dji_media_server:0x3e5c8–0x3e6a8` identifies their destinations.

| Operations | Payload and normal destination |
|---|---|
| Generic commands (1–2) | `setCmdExecute` takes a `String16`, command ID, byte vector, and length. `getCmdExe` takes the string, ID, and requested length, with a byte vector for the reply. Both return an integer service result. See the callback boundary below. |
| Notifications (3–6) | `registerListener` reads a client name and an `IMediaBinderListener` reference (`0x20950–0x20990`). `unregisterListener` removes the named listener. The separate `addNotifyClient` and `deleteNotifyClient` methods take name lists and return zero at `0x146d0`. |
| Named parameters (7–8) | `getParameter` and `setParameter` dispatch on a `MediaDataItem` tag. The parcel contains a `String8` parameter name and one value: `int32`, Boolean byte, double as 64 bits, or `String8` (`0x139b0–0x13cbc`). |
| Media controls (9–29) | The methods select a device, control the recorder and mute state, control Wi-Fi cast, select or format storage, or quit the player. They exchange scalar controls, names, device lists, and status values. |

The C interface gives the caller a local client handle. `media_binder_create` constructs a `MediaBinderClient`, registers its notification handler, and stores the client pointer in the output argument (`libcmediabinder.so:0x2d5c–0x2dc8`).

**One complete parameter example:** `libcmediabinder.so:0x3374` calls `MediaBinderClient::setParameter` for a Boolean. The server compares the name with `kLiveviewIsAudienceMode` at `0x1c98c–0x1c9b4`. The match produces `MediaServiceMessage` ID 63 with one Boolean byte (`0x1caec–0x1cafc`, `0x1cb4c–0x1cb6c`). In `libWorkModeLiveview.so`, that case caches the byte and calls `LiveviewObjectMainStream::setAudienceMode(bool)` if the stream object exists (`0x1b9b4–0x1b9cc`).

**Opaque command boundary:** The normal destinations at `libmediabinder.so:0x144c4` and `0x145d0` are optional set and get callbacks. Each receives its service-side context, command ID, bytes, and length. Neither receives the caller's `String16` as a session handle.

The constructor clears both callbacks. The identified server startup path leaves them unset, and the server has no import for `registerHookFunc`. With no callback, both methods report `-19` as the service result with Binder status OK. No identified stock caller connects either callback to a media consumer.

## 4. Who fills the compressed slot?

**The primary source reads directly from the internal C5 USB device.** The default `0x14` protocol uses a synchronous host bulk-IN transfer. It does not read the WLM fusion list. The [stock WLM profile](g3_wlm_liveview_static.md#data-type-0-receive-backend) also selects interface 3 for its SDR input, through a different reader.

| Primary USB path in `libduml_frwk.so` | Verified operation |
|---|---|
| `0x1009e0–0x100a0c`, `0x4f044–0x4f074` | Open the host transport, claim the selected interface, and read its endpoint descriptors. The attach worker manages device handles. |
| `0x100fc8–0x100ff4`, `0x1030b8–0x1030e8` | Allocate and map the compressed slots. Submit the selected slot at its current byte offset to `usbpri2_recv`. |
| `0x54e84`, `0x51064`, `0x478d4` | The host branch selects `libusb_bulk_transfer_ion` with the physical address and the discovered IN endpoint. The setup requests 1 MiB, despite `usb_recv_len:2040` in the graph. The default timeout is 150 ms. |
| `0x478e4`, `0x103a40`, `0x103c8c` | Return the actual transfer count, accumulate it, and store the completed length at slot `+0x40`. A 1 MiB request does not imply a 1 MiB payload. |
| `0x103e44`, `0x1043dc`, `0x104588`, `0x104d98` | Post and wait on the ready semaphore. Reload the valid length and call the codec with the compressed descriptor. The reclaim path clears the slot at `0x1024a4`. |

The connected G3 supplied its [standard USB descriptors](../work/g3-stock-media-elf-zcmywomx/c5-usb-descriptors.bin) through sysfs. Their SHA-256 is `694e18018290c8cc0459780f33b1b34ec0b9f6227ba0aeb8b4d6dc1fcf5f6bc7`. The descriptor read did not claim an interface or read media.

C5 (`2ca3:1020`) exposed configuration 1, interface 3, alternate 0, bulk IN `0x84` and OUT `0x04`. Both endpoints have a maximum packet size of 1,024 bytes. Interface 0 exposes `0x81/0x01`. WLM configures OUT `0x03`, which does not occur on interface 3 of this device.

On the other side of C5, the [CP queue trace](g3_cp_loaded_trace.md#who-supplies-the-buffer-for-queues-4-and-5) identifies the loan and return of a buffer. It does not connect an internal queue to this USB endpoint. The missing code is the stock Sparrow2 AP reader of those descriptors and the caller of the interface-3 IN writer. The workspace contains the correct `za530_pro/ap.img` container. None of the available AP payload candidates passes its declared checksum. The N3 interface names and G3 diagnostic endpoint writer do not identify this task.

## Cross-generation check and remaining edge

The [stock V1 and Goggles 2 reference comparison](../work/g3-stock-media-elf-zcmywomx/pigeon-codec-gates.json) found 840 identical bytes in the AES-CTR descriptor builder. The V1 codec derives its local enable from the shared algorithm selector. The traced setter for selector 1 copies the first eight state bytes from its caller. The record supplies bytes 9–11. That setter and record do not establish bytes 8 and 12–15. The internal interface accepts session state but does not export it.

The Goggles 2 reference refreshes the codec context but clears its local enable. With dummy selector values 0, 1 and 165, the actual V1 branch selected the transform twice. The Goggles 2 branch never selected it. The traced configuration setter accepts only 0 and 1. Value 165 was a normalization control.

A separate P1 MAC routine calls the same hardware setup and data functions. A common cipher backend does not prove a common media-session contract.

The pinned V1 supplies a positive reference. Message `0x2004` carries the completed node at `+0x18` to task `0xa5`, `MAC_MEDIA_TX`. Its entry is `0x1002d0ec`. The task reserves a ring slot, adds an eight-byte local prefix before the first fragment, and copies the fragment chain into that slot. At `0x1002d4f8` it publishes the count **excluding** the local prefix.

The reader at `0x1008b40c` returns the same slot. The enabled codec calls `0x1013352c(context, slot, count)` at `0x101368f4`. One downstream branch checks all four Annex-B prefix bytes at `slot+8`. A separate branch checks the frame length and sum. Neither test makes an incomplete record a whole picture.

On the G3 modem side, the deterministic CP image contains a complete-SDU path for classes 1 and 6 that inspects `4D/5D/6D` headers. Its two services map to internal CP-to-AP queues 4 and 5. This is a separate branch from the 236-byte local handler. The [offline CP check](../work/g3-stock-media-elf-zcmywomx/g3-cp-header-probe.json) recognized a reference `6D` header. It did not recognize the actual start of channel-1 record 44774. The loaded CP bytes have repeatable hashes but do not match the signed header's additive checksum.

**Missing edge:** a stock component that accepts a protected Pigeon media record with its session and emits the framed compressed stream for WLVDEC. The trace proves a hardware decoder path *after* that edge. It neither supplies the session nor rules out hardware support elsewhere. The static investigation did not change radio, firmware, or playback state.

```sh
PYTHONPATH=. .venv/bin/python tools/verify_g3_stock_liveview.py \
  work/g3-stock-media-elf-zcmywomx --wlm-directory work/g3-wlm-readonly-20261210T233238Z
PYTHONPATH=. .venv/bin/python tools/verify_pigeon_phy_control.py --goggles2-cp \
  work/goggles2-pigeon-za530-reference/key-check/TBIE-2020-02/cp_RTOS.bin
```
