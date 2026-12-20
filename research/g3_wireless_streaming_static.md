# Goggles 3 Wireless Streaming is not an H.264 ingest

## Result

More → Wireless Streaming is a DLNA playback projection into the goggles.
It is not an RTSP, RTP, or raw Annex-B input, and it is not the DJI Fly
"share FPV to the phone" feature. Those are opposite directions.

Vista does not expose a proven external encoded-video port. The only
encoded side branches in the local Pigeon image are an internal file dump
(UAV, command 104) and a USB-RNDIS UDP send on the goggles role (command
106). Neither is a wireless output, and neither is a path into Goggles 3.

Native Vista RF into the G3 modem is unchanged by this. PropView still
waits on an RF-derived Annex-B access unit.

## Three G3 paths that are easy to mix up

| Path | Direction | What the local image actually does |
|---|---|---|
| Wireless Streaming | Phone or PC video → goggles display | `dji_glasses` work modes 3 and 11 log "wifi sink", read a friendly name, then call `media_service_set_workmode_wrap`. Stop path is the import `dlna_dmp_player_stop_wrap`. |
| Share FPV / app liveview | Goggles FPV picture → DJI Fly | `app_liveview_pipe.json` reads local YUV `zv900_liveview_lcdc_chn`, re-encodes AVC at 20 Mbit/s, sends `zv900_app_liveview_chn`. |
| Audience / broadcast | Goggles 3 → other Goggles 3 over SDR | `rc_modem_set_broadcast_mode`. WLM scene bit `0x40` is `WL_AUDIENCE`. |

`secondary_liveview_pipe.json` is a fourth, internal path: USB H.265
640×360 from Sparrow (`vid 0x2ca3`, `pid 0x1020`, interface 0) into
`secondary_liveview_chn`. It is not a host ingest.

## Wireless Streaming evidence

Binary: `dumps/g3-20261209-181836/files/system/bin/dji_glasses`
(AArch64, file offset equals VA on the RX segment).

`gs_set_media_service_workmode_mode` at `0x23cfc`:

- Modes above 11 are rejected.
- Bit mask `0x3f6` sends modes 1, 2, and 4..9 straight to
  `media_service_set_workmode_wrap`.
- Bit mask `0x808` sends only modes 3 and 11 through
  `media_service_get_friendly_name_wrap`, then sets the work mode.
  Both success and failure logs in that branch say "wifi sink".
- The translation table at `0x3fdf0` maps mode 3 → 3 and mode 11 → 11.

The UI player also has `gls_player_play_file`, `playback_player_play_file`,
and `gs_remote_player_select_file_to_play`. The only parsed media URI in
this binary is `media://w=%d,h=%d,uuid=%d` (width, height, uuid of a
library file). The log next to it says "protocol parse". That is file
playback, not a network stream URL.

String absence in `dji_glasses`: `rtsp`, `miracast`, `upnp`, `ssdp`,
`h264`, `hevc`. The DLNA implementation is not in this binary. The
import is unresolved here; `libduml_media.so` is named and is not in the
local dump, so the on-wire DLNA profile is not recovered.

WLM agrees this is a coexistence scene, not a video API. `dji_wlm`
resource-manager bits include `0x80 WL_PROJECTION` beside `0x40
WL_AUDIENCE` and `0x100 PLAYBACK`. In `wlm_cfg.json`, `projection` is a
power scenario (SDR level 5, Wi-Fi level 0). `wifi_liveview` is an
ability flag of the aircraft link (`P` set, `A` clear in this config),
and `hybrid_type_sdr_wifi` is false. `dji_wlm` has no `dlna` or `rtsp`
string.

Public product behavior matches the sink direction and the narrow client.
DJI forum replies describe the menu as projecting whatever is playing on
a phone or computer, and say the original Windows 10 media player is the
supported computer player. That is DLNA "play to" from that player, not
an open socket. A Mac RTSP server, an RTP/UDP blast, or a raw `.h264`
file is not what this menu accepts.

Sources, paraphrased: DJI forum threads 314547 and 316487. The separate
goggles-to-phone feature is "Share FPV to Mobile Device Via Wi-Fi" and
is documented as one phone running DJI Fly. Content was rephrased for
compliance with licensing restrictions.

## Vista encoded output

Already established, not re-tested:

- UAV command 104 arms `/dev/dmi_liveview_store` and writes
  `/blackbox/liveview_dump/uav_liveview_dump_%d.h264` only after a fresh
  SPS. The archived file is zero bytes. It is an on-device file, not a
  host video interface. See `research/dmi_video_paths_static.md`.
- GND command 106 is the goggles-role twin: same encoded H.264 side
  branch, then UDP `sendto(192.168.42.105:8080)` with an 8-byte prefix
  before the Annex-B NAL, and only after the USB gadget state reads
  `CONFIGURED`. That is a cable on the V1/Pigeon goggles, not a Vista
  wireless output, and it is not a connection to Goggles 3. See
  `research/dji_shuttle_rndis_liveview_static.md`.
- `dji_shuttle` has no UVC / `/dev/video` gadget string.

## What this does not unlock

An independent Vista decoder still has nowhere standard to hand live
video to stock Goggles 3. Wireless Streaming might show a file that
Windows Media Player already knows how to cast. It is the wrong latency
class for FPV, the codec and container are not in the dumped binary, and
using it would not be Vista RF reception.

The display boundary that does take Annex-B is still the one in
`research/propview_native_renderer_assessment.md`: one H.264 or HEVC
access unit into the G3 hardware decoder. That stays blocked until an
access unit exists. Do not feed USB or DLNA video and call it PHY
progress.
