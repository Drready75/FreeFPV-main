# Tomorrow's reconnect operator plan

## Objective and limits

Use this as the top-level checklist. Follow the exact commands, validation rules,
and cleanup steps in:

- [`capture-runbook.md`](capture-runbook.md) for the Goggles V1
  `dmi_data_ip` reconnect capture.
- [`g3_iq_capture_runbook.md`](g3_iq_capture_runbook.md) for the optional
  Goggles 3 IQ matrix.

Do not copy commands out of context or improvise around a failed check. **Direct
Vista-to-Goggles-3 RF reception is not working yet.** Phase 1 only observes the
V1 AP-visible IP bridge. Phase 2, if approved, only collects short receive-only
IQ snapshots for offline research; it does not establish a G3 receiver or
recover video.

## Boundary for the whole session

- Use only the user's owned Vista, Goggles V1, and Goggles 3 on a safe bench.
- Keep the existing Vista/V1 binding, channel, power, and stock link behavior.
- No DUSS `09/26/27/34` commands or substitutions.
- No pairing, bind mode, device/service/modem restart, or power cycle used as a
  troubleshooting action. The one normal Vista power-on at the Phase 1 cue is
  the observed reconnect, not a recovery action.
- No memory/register, NVRAM, partition, boot-area, `/system`, `/vendor`, radio,
  gain, or configuration writes. Only the bounded temporary artifact files and
  exact cleanup already specified by the runbooks are allowed.
- No key access, search, extraction, display, or retention.
- No install, deployment, setup, bring-up, executable copy, hook load, module
  load, ADB enablement, or firmware change.
- No raw PCAP, packet payload display, unrestricted logs, CP memory access,
  transmit path, direct runtime L1C access, or unlisted radio command.
- Treat any need for an excluded action as a stop condition, not a reason to
  expand scope.

## Phase 0: identity and read-only checks

**Approval state:** No capture approval has been given. Perform read-only
checks only.

### User physically does

1. Confirm the three units by physical labels and normal stock UI.
2. Confirm the Vista and V1 are already bound. Attach the Vista antenna or a
   suitable dummy load and leave the Vista powered off.
3. Remove propellers and moving machinery from the bench. Close DJI Assistant
   and browser pages that may own the USB interface.
4. Connect Goggles V1 alone for transport mapping. Connect G3 separately only
   if its existing ADB access is already available; do not enable it.

### Agent does

1. Run the host preflight and USB-ownership checks in `capture-runbook.md`
   sections 2–3.
2. Map devices by current ADB `transport_id`, never by the shared placeholder
   serial. Require V1 `pigeon_wm150_gls`; if G3 is checked, require `zv902` and
   the expected firmware/build from the IQ runbook.
3. With the Vista still off, run only the passive V1 preflight, timeout probe,
   narrow `DUSS57` telemetry read, and interface/process checks in
   `capture-runbook.md` section 4.
4. Confirm `dmi_data_ip`, the named stock tools, free storage, and no existing
   `tcpdump`. Disconnect G3 from USB before Phase 1 and re-identify V1 if USB
   topology changed.

### Expected output

- Terminal-only identity and readiness results; no capture artifact.
- One unambiguous V1 transport, expected identities, available
  `dmi_data_ip`, acceptable timeout behavior, narrow telemetry, and no running
  `tcpdump`.

### Stop conditions

Stop before approval if identity or transport is ambiguous, a required stock
command/interface is absent, USB ownership conflicts, an unexpected process is
running, a device re-enumerates without successful remapping, or any workaround
would require an excluded action. G3 is not required for Phase 1; omit it
rather than changing it.

## Phase 1: passive V1 `dmi_data_ip` quick-summary capture

**Approval gate 1:** Obtain one explicit approval before any live capture or
remote artifact creation. The approval covers the exact bounded operation and
cleanup in `capture-runbook.md` sections 5–7, plus private summary-level review
of the resulting text. It does not approve raw packets, payload rendering, a
repeat run, or any Phase 2 action. The 64-byte prefix may include initial
payload bytes even though only `tcpdump -q` text is retained.

### User physically does

1. Keep G3 disconnected from USB and make no settings changes.
2. At the agent's readiness prompt, press Return to arm the cue.
3. Power on the Vista normally only after `POWER ON VISTA NOW` appears.
4. Observe V1 stock video for up to 60 seconds. Report whether video becomes
   normal and stable; do not enter pairing mode or attempt recovery.

### Agent does

1. Follow `capture-runbook.md` section 6 exactly. Create fresh run paths; never
   overwrite or merge an existing path.
2. Start the bounded V1 quick-summary capture only after approval. Require the
   readiness message before giving the power-on cue.
3. Let the run stop at 120 seconds or 1,500 packets. Save only the approved
   identity, pre/post state, capture-control/status, ADB diagnostic, and text
   quick-summary artifacts.
4. Require fresh `sync 1` telemetry and advancing counters, stable video, the
   final packet-statistics footer, no remaining `tcpdump`, text-only artifacts,
   no PCAP, and verified SHA-256 checksums.
5. Pull to the ignored `dumps/reconnect/<run-id>/` path and perform the exact
   remote cleanup in section 7 only after host verification succeeds.

### Expected output

A fresh private host directory containing the artifact set and `SHA256SUMS`
defined by `capture-runbook.md`. The packet-summary transcript may validly be
empty. Do not print it, paste it into chat, commit it, or treat it as proof of
video or key traffic.

### Stop conditions

Use every stop condition in `capture-runbook.md`. In particular, stop on failed
readiness, unstable/no stock link, stale telemetry, rising `dschErr`, missing
footer, binary or sensitive-looking output, a still-running capture, changed
transport, unexpected files, or checksum failure. Do not repeat the reconnect.
If a process remains after the host guard, preserve state for separately
approved PID-specific cleanup; do not signal an unidentified process.

## Mandatory review and decision stop

After Phase 1 cleanup, stop all live work. Privately classify only what the
validated evidence supports:

- empty transcript: valid negative result for this AP-visible bridge and run;
- reconnect-only summaries: possible control-plane correlation;
- sustained summaries during stable video: an AP-visible correlated flow;
- failed validation or unstable link: inconclusive/failed run.

Record artifact path, checksum result, link validity, transcript line/byte
count, and the conservative classification. Do not label a flow as pairing,
keys, video, or an RF path without independent evidence.

The user now decides whether to end the session or consider Phase 2. **Do not
continue automatically. Phase 1 approval does not authorize Phase 2.**

## Optional Phase 2: G3 IQ matrix

Enter this phase only if the user chooses it, the Vista/V1 stock link is stable,
and the G3 volatile hook and capture tool are **already present and responding**.
If either is absent, stop. Do not install, deploy, load, copy, set up, or repair
anything to make this phase available.

**Approval gate 2:** Obtain a second explicit approval using the scope in
`g3_iq_capture_runbook.md` under “Explicit approval checkpoint.” It must cover
the exact 38-snapshot matrix, mask `0x0c`, V1 telemetry brackets, temporary
files, exact cleanup, and `restore`. Earlier or Phase 1 approval does not count.

### User physically does

1. Leave the Vista and V1 in their existing stable stock link. Do not change
   channel, power, pairing, encoder, payload, placement, or antenna layout.
2. Report the displayed settings and physical geometry as observations.
3. Watch V1 video and both goggles throughout. Immediately report instability,
   unusual heat, disconnect/reset, or unexpected UI/radio behavior.

### Agent does

1. Verify both identities by current transport and confirm fresh V1 `sync 1`,
   `DlFreq 2584`, `DlBw 5`, stable video, and non-rising `dschErr`.
2. Read existing hook status and run the existing tool's `ping`. Stop unless
   both pass without setup or modification.
3. Follow the IQ runbook's fixed parameter set, order, telemetry brackets,
   validation, naming, stale-buffer rule, and artifact handling exactly. The
   only Sparrow2 operations are `ping`, `bw 5`, listed `tune`, approved `iq`,
   and `restore`.
4. Keep each accepted 1,310,720-byte snapshot independent and marked
   `continuous=false`. Validate size, status, SHA-256 uniqueness, lane behavior,
   and fresh pre/post V1 telemetry for every attempt.
5. If `bw` or `tune` was successfully issued, run the runbook's exact
   `restore` on completion or early capture failure and verify its documented
   success response. Do not perform a full hook revert under this plan.

### Expected output

A fresh `captures/g3-iq-<UTC>/` run with the run metadata, append-only manifest,
per-attempt status and V1 telemetry, accepted IQ files, and clearly separated
rejected attempts specified by the IQ runbook. A complete success has 38
accepted snapshots. This dataset supports offline RF characterization only.

### Stop conditions

Apply every IQ-runbook stop condition. Stop on missing/changed hook or tool,
identity/transport ambiguity, telemetry or link failure, unexpected size/hash
or lane behavior, one failed stale-buffer recovery, any command/parameter
outside the approved set, failed pull/validation, G3 instability, or failed
`restore`. Do not reset, restart, retune beyond the documented recovery, deploy,
or improvise recovery.

## Final cleanup and closeout

1. Confirm no V1 `tcpdump` remains and Phase 1's exact remote run directory is
   absent. Keep its verified host evidence private under ignored `dumps/`.
2. For Phase 2, delete only each exact remote temporary IQ file after its pull,
   size, and hash verify. Confirm `restore` if `bw` or `tune` ran. Preserve the
   pre-existing volatile hook state; removing it requires a separate plan and
   approval.
3. Do not recursively delete shared temporary directories or delete unknown
   files. If validation failed, retain evidence and stop rather than broadening
   cleanup.
4. Record approvals, phase reached, stop reason if any, host artifact paths,
   checksum/manifest status, link observations, and cleanup/restore results.
5. Close the terminal to clear its session variables. Leave devices in their
   observed safe state; do not add a restart or power cycle as a final step.
