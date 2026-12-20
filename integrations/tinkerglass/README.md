# Tinkerglass integration snapshot

This directory preserves the complete project-owned `vista_v1_rx` module
snapshot without vendoring the upstream Tinkerglass runtime or build system.
The snapshot consists of the module manifest, module README, application source,
and bundled license terms. No upstream Tinkerglass source file is copied here.

Exact upstream build dependency used during development:

```text
repository:       https://github.com/tinkerglass-org/tinkerglass
commit:           c34912d383b710ae0134c284d64f77148b5412d7
upstream license: AGPL-3.0
module license:   AGPL-3.0-or-later
```

The module's AGPL-3.0-or-later declaration is in `vista_v1_rx/mod.json` and its
source header. The bundled GNU AGPL v3 terms are in `AGPL-3.0.txt`.

To build the snapshot, check out the exact upstream commit above, copy
`vista_v1_rx/` into its `mods/` directory, and run:

```sh
./tg dev build --only=vista_v1_rx --experimental
```

The module is intentionally status-only and fail-closed. It has no live radio,
DUSS, tune, pairing, memory-write, or transmit backend.

Do not interpret an installable bundle as direct Vista compatibility. Live RF
remains blocked on PHY/reference/FEC completion and a reviewed receive-only
Sparrow2 data path.
