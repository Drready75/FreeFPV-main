# G3AR assessment for Vista-to-G3 work

## Source reviewed

- Repository: `hambats/g3ar`
- Commit: `fafe9e541aacae18e9842850c928f3ca68716d80`
- License: MIT for G3AR source only

The source was inspected read-only. It was not built, deployed, or run on the
project G3.

## What G3AR proves

G3AR establishes a viable, native G3 graphics output path:

| Plane | Role |
|---:|---|
| 4 | stock live video, tiled NV12, owned by `dji_media_server` |
| 6 | ARGB overlay, between video and stock UI |
| 5 | stock UI/HUD |
| 7 | read-only composed BGRX writeback |

Its `g3ar` binary acquires display plane 6 through `libduml_hal.so`, allocates
BGRA buffers through `libduml_fb.so`, pushes frames, then releases the plane.
It demonstrates that a project-owned renderer can display arbitrary ARGB output
in the G3 DVR composition while preserving stock plane-4 video and plane-5 HUD.

`g3cap` is an output-only diagnostic: it dumps composed plane 7 through
`/proc/display/testcmd`, JPEG-encodes it, and writes framed `G3CJ` images to
stdout at roughly 7 FPS. It is useful to validate an eventual rendered result,
but cannot inject video.

## Relevance to Vista support

G3AR helps after a receiver produces decoded pixels or a host relay has decoded
H.264:

```text
Pigeon/Vista decode or relay output
  -> decoded RGB/BGRA frame
  -> project-owned plane-6 renderer
  -> visible overlay on G3 display/DVR
```

This is a fallback display proof path. It does not use the G3 hardware video
decoder and would place a full opaque frame above stock plane 4. The efficient
native end state remains a validated H.264 ingress into the media-server/OMX
plane-4 path.

G3AR therefore complements, rather than replaces, the previously found WLM and
media-server work:

```text
CP/RLC SDU -> WLM 0x6d packet -> stock media input -> plane 4
```

## What it does not provide

G3AR does not expose or change:

- Sparrow2 RF input;
- Pigeon PHY, CEVA DSP, FEC, or session handling;
- `mac_rx`/RLC CP buffers;
- WLM data type 0 producer;
- H.264/H.265 decoder injection;
- plane-4 ownership or tiled-NV12 write protocol.

Its `g3cap` path is display capture, not a decoder or external-video ingress.

## Safety and integration boundary

The full G3AR launcher is more invasive than required for this project. It
stops `dji_arhome`, restarts `dji_glasses` with an `LD_PRELOAD` telemetry hook,
and project documentation describes permissive SELinux on verified kernels.
The source notes a possible HUD loss after restarting `dji_glasses`.

Do not run `g3ar.sh`, its Android app, SELinux changes, or the telemetry hook
as part of receiver research.

If needed later, adapt only a minimal independently reviewed plane-6 renderer:

1. no service stop/restart;
2. no `LD_PRELOAD`;
3. no SELinux policy change;
4. acquire plane 6 only after confirming its owner is idle;
5. push a bounded test card first;
6. push a transparent frame and release plane 6 on every exit path;
7. keep plane 4 and plane 7 read-only.

The G3AR source is MIT, but it links DJI `libduml_hal.so` and `libduml_fb.so`.
Those proprietary libraries must be obtained from the owned device for local
linking only and must never be committed or redistributed.
