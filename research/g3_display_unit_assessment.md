# DJI Goggles 3 Display Unit research assessment

## Source reviewed

- Repository: `ggurov/dji-goggles3-display-unit`
- Public README and supplied June 2026 agent brief
- Local comparison target: `dumps/g3-20261209-181836/files/system/etc/dji.json`
  from the project G3 fw1600 inventory

The supplied brief contains sensitive device, slot, calibration, identity, and
firmware-workspace details. None of those materials are copied into this
repository. This note retains only public structural conclusions relevant to
receive-only Vista research.

## Confirmed local match

The brief's retail-v1300 `multi_type_compatibility` table exactly matches the
project's fw1600 archived `dji.json` table:

```text
wa520, wa233, wa140, wm1695, wa521,
za530_lite, za530_pro, wa020, wa530
```

The same properties are present:

```text
status=1
switch_ap_mask=0
pair_auto_switch=0
firmware roots under /vendor/modem_firmware/sparrow2 and /cali/sdr/nvram
```

No entry identifies Pigeon, Vista, LT150, WM150, or the DJI FPV Air Unit V1.
This is strong evidence that ordinary G3 compatibility is personality-driven
and that Vista support is not a dormant table entry in the observed retail
configuration.

## What this helps

1. **Confirms the architectural boundary.** `dji_sdrs_agent` owns a code-driven
   personality switch: select a named modem firmware/NVRAM pair, validate it,
   copy it into active locations, and reset the modem. Manual edits to
   `pigeon_current_type` are not a safe substitute for that path.

2. **Narrows the stock-support hypothesis.** A native compatibility toggle would
   require both a table entry and a matching Sparrow2 modem personality. Neither
   is present for Vista/Pigeon in the observed G3 configuration. Direct RF work
   must therefore recover/adapt the Pigeon PHY or find a bounded shared stock
   processing boundary; it should not seek a simple UI/config switch.

3. **Supports later display work.** The brief independently corroborates the
   known plane split: plane 4 media video and plane 5/6 ARGB graphics. Its
   proposed PC-monitor/media-plane direction is relevant to a relay proof of
   concept after valid H.264 access units exist.

4. **Documents a candidate static target.** The named `dji_sdrs_agent` routines
   (`sa_update_multi_drone_type`, `sa_switch_multi_firmware`, firmware/NVRAM
   copy and integrity functions) give useful search terms for local string and
   control-flow analysis. They are not permission to invoke a personality switch.

## Non-use boundary

Do not use the repository's A/B slot flashing, `unrd` slot changes, firmware
reconstruction, modem-personality changes, NVRAM copying, `pigeon_current_type`
edits, retail-root/SELinux procedures, pairing actions, vendor-bulk write
commands, or service-hygiene modifications in this project.

Those actions are unnecessary for receive-only Vista PHY research, could alter
G3 compatibility state, and do not provide a Pigeon personality. All G3 work
remains volatile, bounded, and stock-restorable.

## Next static use

Search the local fw1600 `dji_sdrs_agent` only for the personality switch's
read-only state/config flow and its relationship to WLM/media ownership. Use
that to distinguish stock O3/O4 personality management from the custom
Vista/Pigeon receive path. Do not attempt to add, substitute, or switch any
personality.
