# OpenG3 Source Analysis — display injection, PC-mirror path, persistence

Read-only analysis of the public repo `LeZed97/OpenG3` (AGPL-3.0), cloned to
`~/Downloads/vista-g3/ref/OpenG3/`. No repo code, build script, or installer was
executed; no device was touched. Paths below are relative to that clone. Every concrete
claim cites `file:line`. Compared throughout against the sibling OpenDJI analysis
(`research/opendji_pipeline_notes.md`, the "OSDR 640×360 ARGB canvas → mod_sdr_view →
compositor dmabuf blit → duss_hal_display_push_frame → dji_display 'I' ioctls" path).

---

## Summary — is OpenG3 a better way to get a decoded frame onto the G3 screen? (READ THIS)

1. **Yes, for an H.264 feed: OpenG3's "sim receiver" is the clean path and is a different,
   higher-level mechanism than OpenDJI's dmabuf-scrape.** It hands H.264 access units to
   DJI's *own* OMX hardware-video pipeline (reader → `vc8000d` HW decoder →
   `iv_renderer.yuv.overlay` onto hardware **display plane 4**), full-screen **1920×1080 at
   up to 100 img/s**, "Verified on-device … no decoding error" (`goggles/mods/sim/receiver.c:31`,
   pipeline JSON `:59-70`). It never touches `/dev/fb`, never scrapes `/proc/self/maps`
   for a compositor dmabuf, and never hooks `duss_hal_display_push_frame` — OpenG3 contains
   **no** `duss_hal_display_push_frame` reference at all (confirmed by grep). This is the best
   match for a relay that can deliver (or re-encode to) H.264.
2. **If the feed must stay raw (no H.264):** OpenG3's overlay uses the firmware's Embedded
   Wizard UI toolkit — it creates a `Graphics::Canvas`/`Views::Image`, locks the canvas
   bitmap and `memcpy`s BGRA (or converts I420/NV12) pixels into it, then invalidates the
   view (`goggles/mods/theme/overlay.c:196-227,767-791`). Cleaner than dmabuf-scraping, but
   it is a **480×270 corner**, interface-drawn at **~50 img/s** (`overlay.c:44-48`, ARCHITECTURE
   "about 50 img/s"). There is no full-screen *raw* path shipped.
3. **Net:** For low-latency full-screen live video, re-encode the externally-decoded frames
   to H.264 (low-latency, no B-frames, 1 IDR carrying SPS/PPS) and push them through the
   sim-receiver path — it reuses the stock silicon decoder + display plane and is proven at
   1080p100. OpenDJI's OSDR path is better only if you are stuck with raw pixels AND cannot
   touch the OMX graph; even then OpenG3's EW-canvas overlay is a cleaner raw option than
   dmabuf-scraping, just size/fps-limited.
4. **License caveat:** OpenG3 is **AGPL-3.0-or-later** (`LICENSE`, `NOTICE`, SPDX headers on
   every source file). Strong network copyleft — see the License section at the end before
   reusing any of this code.

---

## 1. Display / overlay injection — two distinct mechanisms, neither is OpenDJI's

OpenG3 does **not** reuse OpenDJI's approach (no dmabuf scrape, no compositor re-push, no
`dji_display` ioctls in-repo). It has two independent on-screen paths:

### 1a. Overlay corner — via the firmware's Embedded Wizard (EW) UI object model
- **Mechanism:** `mod_theme`'s overlay is `LD_PRELOAD`-interposed into `dji_glasses` and
  resolves the firmware's EW symbols by name: `EwNewObjectIndirect`, `EwLockObject`,
  `GraphicsCanvas_OnSetFrameSize`, `GraphicsCanvas_Update`, `ViewsImage_OnSetBitmap`,
  `CoreGroup__Add`/`AddBehind`, `CoreGroup__InvalidateArea`, `EwLockBitmap`/`EwUnlockBitmap`,
  and the vtables `__vmt_GraphicsCanvas` / `__vmt_ViewsImage` / `__vmt_CoreGroup`
  (`goggles/mods/theme/overlay.c:79-99`).
- **Build:** it `new_obj`s a Canvas + Image, sets canvas size, calls `GraphicsCanvas_Update`
  to allocate the bitmap, then adds the Image view to the UI root group *behind the menu
  layer* (`overlay.c:767-791`, placement `ovl_place` `:800-840`).
- **Pixel push:** `ovl_paint` reads the canvas bitmap pointer at `canvas+0x28`, calls
  `EwLockBitmap`, and `memcpy`s a row of BGRA (`0xAARRGGBB` stored byte-order B,G,R,A) when
  pitch is 4, else writes B/G/R/A per pixel, then `EwUnlockBitmap`
  (`overlay.c:196-227`). The frame reaches glass because the host interface redraws the view
  after `CoreGroup__InvalidateArea` — **no direct framebuffer or compositor call**.
- **Format / resolution:** canvas is **480×270**, `OVL_W×OVL_H` BGRA8888; placed at (40,40)
  (`overlay.c:44-48`). Feed sources: the goggles' own camera (NV12 1280×720→480×270,
  `cam_shrink` `overlay.c:316-341`) or a PC window (BGRA or I420, `pc_upscale*`
  `overlay.c:651-691`), selected by `/data/openg3/sel/overlay` = "camera"/"pc"
  (`overlay.c:720-733`). Rate ~50 img/s (ARCHITECTURE "about 50 img/s"; curved OSD column-by-
  column to avoid dropping to ~12).
- **Call sequence (per frame):** feed thread writes pixels into a triple buffer →
  `overlay_tick` (every main-loop pass) → `cam_show(g_ovl_canvas)` → `ovl_paint(canvas, pic)`
  → `CoreGroup__InvalidateArea` over the 480×270 rect (`overlay.c:940-1003`).

### 1b. Full-screen video — via DJI's OMX "simulator" pipeline onto hardware display plane 4
- **Mechanism:** `sim_receiver` (a standalone `/vendor/openg3/apps/stream/sim_receiver`
  binary, not an interposed .so) builds a 3-node DJI OMX graph from a JSON string and runs
  it with DJI's own `libMediaPipeBuilder.so` / `libMediaSimulatorLinker.so`
  (`goggles/mods/sim/receiver.c:177-200` dlopen+dlsym of `OMX_Init`, `dji::OmxGraph::getNode`,
  `dji::PipeBuilder`, `dji::MbPipeLinker`).
- **The graph** (`receiver.c:59-70`): `OMX.dji.video_reader.avc.mdc` (MDC-channel source) →
  `OMX.dji.video_decoder.avc.vc8000d` (**hardware AVC decoder**, colorFormat YUV420P) →
  `OMX.dji.iv_renderer.yuv.overlay` (**hardware display-plane sink**). Each node is pinned to
  1920×1080. Head comment names the sink as "hardware display plane 4, under the interface's"
  (`receiver.c:14`).
- **Frame push:** `send_au` grabs a free `dji::MbPipeLinker` buffer, `memcpy`s the Annex-B
  access unit into `lb.vaddr`, stamps width/height/length/pts into the DUSS stream-buffer
  struct (`sb+0x30`=1920, `+0x34`=1080, `+0x40`=len, `+0x1c0`=pts) and calls
  `MbPipeLinker::sendBuffer` (`receiver.c:202-219`). On first frame it primes all 10 buffers
  with the IDR (`receiver.c:385-389`).
- **Panel timing:** `sim_receiver` *interposes* `duss_hal_display_timing_set` (exports it so
  its symbol wins over libduss_hal) to pin the panel to 60 Hz (`DUSS_..._60_0000HZ_2`, index
  1942) only when the PC runs at 60 and the Pixelworks-Iris bridge DT lists that timing; else
  it keeps DJI's native 100.08 Hz, and restores the panel's prior timing on exit
  (`receiver.c:221-258,279-293,304-307`). This is the **only** `duss_hal_*` symbol OpenG3
  touches, and it is for refresh-rate, not frame push.
- **Compositing:** the HW video plane sits *below* the interface plane, so `mod_theme` just
  hides the opaque wallpaper/OSD UI layers (`CoreGroup__OnSetVisible`) while the sim lock
  `/tmp/openg3_sim_on` is held — menus stay drawn over the video (`overlay.c:822-916`).
- **Format / resolution / rate:** input H.264 Annex B, 1920×1080, each IDR carrying its
  SPS/PPS, framed `[u32le size][u32le seq][access unit]` (`receiver.c:7-8,376-378`); decoded
  YUV420P; **1080p up to 100 img/s, verified on device** (`receiver.c:5,31`).
- **Confidence:** HIGH that this is the shipped mechanism and format (explicit JSON + struct
  offsets + "Verified on-device" comment). MEDIUM on the exact display-plane number / that no
  stock decode-error path exists beyond what the comment asserts — not independently verified
  from a firmware image.

---

## 2. PC-mirror / streaming path INTO the goggles over USB (the relay-relevant direction)

This is OpenG3's "PC Mirroring": PC → goggles. (The reverse, goggles→PC LiveView/Studio, is
the `studio/tap.c` tap relayed by `g3stream --capture`; not the "into goggles" question.)

### Host side — `desktop/openg3-core/src/sim.rs` (Windows, `#![cfg(windows)]`)
- **Capture + encode:** Windows.Graphics.Capture grabs the chosen window; the GPU video
  processor fits it to 1920×1080 NV12; a Media Foundation **hardware H.264 encoder**
  (NVENC/AMF/QuickSync, low-latency, no B-frames) compresses it, falling back to Windows'
  software encoder where no HW encoder opens (`sim.rs:7-14,195-215`). Bitrate peak-VBR
  mean 30 / peak 50 Mbit/s (`sim.rs:76-78`).
- **Framing:** each access unit is written to a TCP socket as
  `[u32le size][u32le sequence][access unit]`; a size-0 record is a latency ping
  (`sim.rs:1018-1021,1070-1074`).
- **Transport:** `adb forward 8099:8099`; on the goggles a `toybox nc` bridge pours the TCP
  socket into the receiver FIFO and sends feedback back up the same socket:
  `setsid toybox nc -L -p 8099 sh -c 'cat {SIM_FB} & cat > {SIM_PIPE}'`
  (`sim.rs:65-66,701-726`). PC connects to `127.0.0.1:8099` (`sim.rs:725`). Measured
  ">80 Mbit/s" over the adb tunnel (`sim.rs:70-73`). (ARCHITECTURE cites 215 Mbit/s for the
  g3stream capture link via the same nc-bridge technique.)
- **Receiver control:** the PC writes `echo {fps} > /data/local/tmp/openg3_sim_rate` then
  `echo s > /tmp/openg3_vst_cmd` to start, `echo x` to stop (`sim.rs:61-64,688,698`).
- **Latency feedback:** reads `[u8 kind][u32le seq]` records back off the socket
  (`sim.rs:851-863`); goggles echo `FB_DISPLAYED` when a picture is handed to the decoder and
  `FB_PONG` for a ping.

### Goggles side
- **Command dispatch:** `mod_control` runs a background thread reading `/tmp/openg3_vst_cmd`;
  's' starts / 'x' stops the sim receiver (`goggles/mods/control/mod.c:44-46,1127-1128`).
- **Launcher:** `sim_cmd` makes the two FIFOs and execs the receiver from `dji_services`
  domain (needed to reach the media data center / decoder / display, and `/vendor` is only
  exec'able from here, not from the adb shell): `mkfifo … openg3_sim_pipe … openg3_sim_fb;
  LD_PRELOAD= /vendor/openg3/apps/stream/sim_receiver openg3_sim_pipe openg3_sim_fb`
  (`control/mod.c:1006-1020`, rationale `:998-1005`).
- **Receiver:** reads the pipe and plays it through the OMX graph in §1b
  (`goggles/mods/sim/receiver.c:365-396`).
- **USB mode:** the goggles' USB-C defaults to "send video to a phone"; `mod_control`'s
  "USB-C PC mode" row flips DJI's PC OTG role (`set_otg_switch_wrapper`) so a C-to-C cable
  carries data+charge (`control/mod.c:547-560`, PROVISIONING "Before the first install"). The
  apps reach the goggles over DJI's DUML bulk **interface 4** (WinUSB on Windows), ADB over
  that (PROVISIONING, ARCHITECTURE "interface 4 … bound to WinUSB").

The **overlay** PC mode (§1a) is a second, lighter PC→goggles path: raw BGRA/I420 frames
`[u16 w][u16 h][u32 seq][pixels]` down `/data/local/tmp/openg3_overlay_pipe` via the same
adb-forward+nc bridge, no decoder — the interface draws them in the corner
(`overlay.c:628-645,682-739`).

---

## 3. Persistence / mod-loading and reversibility

- **Loader:** `openg3_loader.so` is `LD_PRELOAD`'d into `dji_glasses` ahead of the mods; its
  constructor walks `$LD_PRELOAD` and calls each mod's `openg3_mod_init`/`openg3_mod_register`
  (`goggles/loader/openg3_loader.c:4-18,72-105`). Mods interpose firmware functions directly;
  the loader injects nothing itself (`:15-17`).
- **Boot persistence mechanism:** OpenG3's PC-side ELF patcher (`openg3-core::gpshook`)
  appends a `DT_INIT` constructor to the user's **own** `/vendor/lib64/gps.default.so`; the
  injected PIC stub (`goggles/gpshook/openg3_gps_ctor.S`) double-forks and `execve`s
  `/system/bin/sh /vendor/openg3/openg3_boot.sh` detached, then returns so `dji_sys`/GPS carry
  on (`openg3_gps_ctor.S:4-11,24-82`). `dji_sys` loads that lib early at boot in SELinux
  domain `dji_services`, so the launcher inherits that domain (`openg3_boot.sh:7-13`).
- **Does it write /system?** No. Everything persistent lives under **`/vendor/openg3/`**
  (loader, mods, boot script, preload list, version stamp) and the patched `/vendor` copy of
  `gps.default.so`; runtime state under `/data`. SAFETY forbids defeating secure boot and
  touching `/system` or the radio firmware (`docs/SAFETY.md` "Scope boundaries"). (Note the
  boot script execs the stock `/system/bin/dji_glasses` but does not modify it —
  `openg3_boot.sh:42,96`.)
- **How it claims to be safe / reversible:**
  - **Extract→check→patch→push, never ship DJI blobs:** the device library is pulled from the
    user's goggles, SHA-256-checked against the known fw 01.00.1600 original, patched locally
    on the PC (OpenG3's own patcher), pushed back with the original **backed up on the
    goggles** (`docs/PROVISIONING.md` "Core rule", install flow).
  - **Watchdog + stock fallback (anti-brick):** kill-switch `/data/.openg3_disabled`; a
    cross-boot counter self-disables after `MAXFAIL=5` un-acked boots but resets after a
    `GRACE=45`s healthy boot; within-session supervisor respawns on crash and gives up after
    5 crashes/120s, handing the display back to the stock `dji_glasses`; aborts rather than
    run two instances (`goggles/scripts/openg3_boot.sh:20-27,37-122`).
  - **Uninstall:** "Uninstall, clean & reboot" removes every OpenG3 file and restores the
    original library (SHA-256-verified) (`docs/PROVISIONING.md` install flow step 5;
    SAFETY "Restore-to-stock … mandatory").
  - **SELinux:** persistent mods run under **enforcing**; PC-driven features flip SELinux to
    **permissive for the session only** (reboot restores enforcing), never persisted
    (`docs/SAFETY.md` anti-brick rule 3, ARCHITECTURE "SELinux"). The session launcher uses
    `runcon u:r:dji_services:s0` (`openg3_inject.sh:27,93`).
  - **Ultimate recovery:** DJI Assistant reflash restores `/vendor` and "must never be
    designed out" (`docs/SAFETY.md` anti-brick rule 1).

---

## 4. What is reusable for rendering a live H.264 / raw feed onto the G3 with low latency

**Most reusable (recommended for a relay):**
- **The entire sim-receiver pattern** (`goggles/mods/sim/receiver.c`): the OMX graph JSON
  (`:59-70`), the dlopen/dlsym of DJI's `libMediaPipeBuilder`/`libMediaSimulatorLinker`/
  `libOmxCore`/`libOmxGraph` (`:177-200`), the `MbPipeLinker` buffer fill + `sendBuffer`
  (`:202-219`), the VC8000D "replace buffer" setup and the prime-all-buffers-with-IDR trick
  (`:354-389`), and the "don't tear the pipeline down on exit, let process death clean it"
  work-around for a media-server crash (`:295-307`). This is a working recipe to push H.264
  AUs at 1080p100 onto the stock HW decoder + display plane. If you have an *external H.264*
  stream, this is almost a drop-in: feed its Annex-B AUs (each IDR with SPS/PPS) into the FIFO
  in `[u32le size][u32le seq][AU]` framing.
- **The transport** (`desktop/openg3-core/src/sim.rs:701-726`): `adb forward` + a `toybox nc`
  bridge into a `dji_services`-domain FIFO is a clean, measured (>80 Mbit/s; 215 Mbit/s seen
  for capture) USB tunnel that sidesteps `adb exec-out` throughput and SELinux domain limits.
- **The launcher/domain trick** (`control/mod.c:998-1020`): a command FIFO consumed by a mod
  already running in `dji_services` to exec a `/vendor` binary with media/decoder/display
  permissions the adb shell lacks.
- **Latency instrumentation** (`receiver.c:54-57,380,390`; `sim.rs:851-863`): per-picture
  sequence echo at decoder-input + ping/pong, giving a PC→decoder latency number.

**Reusable for a raw framebuffer feed (no encoder):**
- The EW-canvas overlay (`overlay.c:196-227,767-791`) draws arbitrary BGRA/I420 via the
  firmware's own UI objects — clean and compositor-friendly, but 480×270 corner, ~50 img/s.
- **Idea (plausible, UNVERIFIED):** the OMX sink `OMX.dji.iv_renderer.yuv.overlay` takes
  **YUV420P** on its input port (`receiver.c:69-70`). A 2-node graph (an MDC-channel source →
  the renderer, dropping the `vc8000d` decoder node) could in principle push **raw YUV420P**
  full-screen onto display plane 4 at panel rate, avoiding any encode/decode. The repo does
  not do this — it is an inference from the graph structure and would need validation on the
  node's accepted buffer layout and whether a non-decoder source can own the `local_mdc`
  channel. Confidence LOW; flagged as the single most promising extension for a raw,
  full-screen, low-latency relay.

**Low-latency tuning already encoded:** HW encoder, no B-frames, peak-VBR (`sim.rs:76-78`);
match panel refresh to source rate to avoid 2:2:1 ghosting (`sim.rs:goggles_rate`,
`receiver.c:221-240`); Pixelworks-Iris bridge only accepts timings its DT lists, else the
panel goes white until reboot (`receiver.c:233-238`) — a real hazard to respect.

---

## Confidence and gaps
- HIGH: the two display mechanisms, formats, resolutions, the H.264 framing, the transport,
  persistence model, and reversibility — all read directly from source with explicit structs,
  JSON, and SPDX-tagged comments; several carry "Verified on-device" notes.
- MEDIUM: exact display-plane index ("plane 4" is a code comment, `receiver.c:14`); the claim
  that leaving the pipeline up avoids a media-server crash (stated as observed, not provable
  from source); panel-timing indices (fw 01.00.1600 specific).
- LOW / UNVERIFIED: the raw-YUV-into-iv_renderer idea (§4) is my inference, not in the repo.
- Not examined in depth: `studio/tap.c` (goggles→PC capture, the opposite direction),
  `desktop/openg3-core/src/{h264,mfdec,video,mirror}.rs` (PC-side *decode* of the goggles'
  stream, not relevant to pushing INTO the goggles), `mod_theme` theming/wallpaper internals.
- OpenG3 targets **DJI Goggles 3, firmware 01.00.1600** and is explicitly **UI/overlay/
  streaming only** — it "does not include … code that … modifies the radio subsystem firmware
  or changes RF behavior" (`docs/SAFETY.md` "Scope boundaries"). It is orthogonal to the
  Sparrow2 RF/IQ work in the OpenDJI/AnalG3N analysis; the overlap is purely the *display*
  question, where it offers a cleaner answer.

## License
- **OpenG3 is AGPL-3.0-or-later** (`LICENSE` = GNU AGPL v3; `NOTICE`; every source file carries
  `SPDX-License-Identifier: AGPL-3.0-or-later`). This is **strong network copyleft**: AGPL §13
  additionally requires that if you run a modified version to interact with users *over a
  network*, you must offer those users the complete corresponding source. Copying OpenG3's
  code (e.g. `receiver.c`, `overlay.c`, `sim.rs`, the gpshook stub, the boot scripts) into our
  relay would place the combined work under AGPL-3.0 and trigger that obligation. The bundled
  third parties are permissive and AGPL-compatible (adb Apache-2.0, egui/png/most crates
  MIT/Apache-2.0, stb_truetype public-domain/MIT — `NOTICE`). **Recommendation:** treat OpenG3
  as a *reference specification* of the DJI OMX pipeline + transport (names, JSON, struct
  offsets, FIFO protocol are facts about DJI's firmware, not OpenG3's copyrightable
  expression) and write our own implementation, rather than lifting its source, unless we are
  prepared to AGPL-license the relay.
</content>
</invoke>
