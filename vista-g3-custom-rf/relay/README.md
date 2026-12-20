# vista-g3-relay

Put **Caddx Vista / DJI Air Unit V1** video on **DJI Goggles 3**, with the V1 goggles cabled
**directly** to the G3 over USB-C — **no PC/Mac in the data path**.

This is the relay path, chosen after the direct-RF path was shown blocked at two independent
walls (G3's locked Ceva DSP can't be reprogrammed to demod the V1 waveform; the V1 PHY /
plaintext isn't reachable without Ceva tooling — see `../research/findings.md`). The relay
reuses the one thing that is fully proven on owned hardware: the V1 goggles' **cleartext
H.264 re-encode**, which decodes with zero errors (`../captures/v1tap`).

> **Status: BUILT, NOT INSTALLED.** All four ARM binaries cross-compile clean into `build/`.
> Nothing has been pushed to or run on any device. The launch scripts are reference only.

## Pipeline

```
 Vista ──RF──▶ V1 goggles ──────────────── USB-C cable ───────────────▶ Goggles 3
                │                                                          │
          [v1_tap]  taps the goggles' DMI media bus (GND_STO re-encode),   │
          emits framed Annex-B H.264 (SPS/PPS prepended to every IDR)      │
                │                                                          │
          [v1_usb_send]  V1 in USB *host* mode; bulk-OUT ───────────▶ [g3_ffs_recv]  FunctionFS
                                                                     bulk-OUT ▶ stdout ▶ FIFO
                                                                           │
                                                                     [g3_sink]  OMX:
                                                                     vc8000d HW decode
                                                                     ─▶ iv_renderer plane 4
                                                                     (full-screen, HW)
```

Framing (`src/frame_proto.h`): `[u32le size][u32le seq][AnnexB access unit]`, `size==0` = ping.
Identical in shape to DJI's own simulator-receiver input, so the tap feeds the sink byte-for-byte.

## Components

| Binary | Runs on | Role |
|---|---|---|
| `v1_tap` | V1 goggles | DMI media tap → framed H.264 (reuses the proven `tools/native/dvtap.c` protocol; adds SPS/PPS-on-IDR + Annex-B normalisation + relay framing) |
| `v1_usb_send` | V1 goggles | framed H.264 → USB bulk-OUT via raw usbfs (host mode) |
| `g3_ffs_recv` | Goggles 3 | USB bulk-OUT → stdout, via a FunctionFS bulk function |
| `g3_sink` | Goggles 3 | framed H.264 → standard OpenMAX IL decode (`OMX.dji.video_decoder.avc.vc8000d`) tunnelled to the display sink (`OMX.dji.iv_renderer.yuv.overlay`, plane 4) |

## Build

```sh
./build.sh            # NDK=/path/to/android-ndk if not at the default
```

Produces `build/{v1_tap,v1_usb_send,g3_ffs_recv,g3_sink}` (ARM32, bionic, dynamic).

## Install / run — LATER, not done yet

`scripts/v1_up.sh` (source+host) and `scripts/g3_up.sh` (device+sink) are the reference
launchers. Before running them, resolve the `<<VERIFY>>` items below.

### On-device unknowns to confirm at install (do these first)

1. **V1 USB host mode + Vbus (the make-or-break).** The V1 goggles' DWC3 (`f0100000.usb`) is
   dual-role (kernel has `dwc3`/`xhci-hcd`; debugfs `mode` reads `device` now). Confirm it
   switches to **host** via `echo host > /sys/kernel/debug/f0100000.usb/mode` **and** that it
   sources 5 V Vbus so the G3 enumerates. If the port can't source Vbus, a USB-C cable that
   injects external 5 V, or a powered hub, may be needed — still no PC in the data path.
2. **G3 as the USB device.** The G3 normally presents its adb/DUML composite gadget. Add an
   `ffs.relay` function to its existing configfs gadget (don't tear the gadget down); confirm
   the UDC stays bound so the V1 host enumerates the new interface.
3. **Bulk interface/endpoint numbers.** After enumeration, read the G3's
   `bInterfaceNumber` + bulk `bEndpointAddress` and pass them to `v1_usb_send`.
4. **G3 OMX specifics.** Confirm against the device's `libOmxCore.so` / a quick probe:
   port indices (code assumes dec in=0/out=1, ren in=0), that `iv_renderer` targets display
   plane 4 by default (else it needs a SetConfig to select the plane), and the IL struct ABI
   matches `src/omx_il_min.h`. The sink must run in the `dji_services` SELinux domain.
5. **Source command.** `v1_tap` defaults to `GND_STO_START` (102, the proven DVR re-encode).
   `GND_LV_START` (0, live view) may be lower latency but its payload framing is less proven.

### Safety / reversibility

- Everything is volatile: `setprop ctl.start dji_glasses` + `echo device > .../mode` on the V1
  and unmounting FFS + removing the gadget function on the G3 restores stock. No `/system` or
  flash writes anywhere. Follow the project rules in `../README.md` and `../research/`.

## Licensing

GPL-3.0 (matches the parent workspace). This code is an independent implementation. The DJI
OMX component names, the decode→plane-4 topology, and the DMI media protocol are **facts**
about DJI's firmware (established in `../research/openg3_notes.md`,
`../research/opendji_pipeline_notes.md`), not copied source. OpenG3 (AGPL-3.0) and OpenDJI
(MIT) were used as reference specifications only — no lines were lifted. If you later vendor
any OpenG3 source, the AGPL network-copyleft obligations attach.
