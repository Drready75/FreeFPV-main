# Public CevaFirmwareGenerator assessment

Source assessed:

```text
https://github.com/helocy/CevaFirmwareGenerator
commit 9b7dc75f46cf22c64641613e20148f15fb56c900
```

Offline source review only. No executable from the repository was run.

## What it is

This is a C# Rockchip firmware packager, not a CEVA disassembler, assembler, or
instruction decoder. It expects the proprietary/licensed CEVA Toolbox utility
`coffutil.exe` and a CEVA executable/archive as inputs:

```text
coffutil.exe -c -b RKDSP <input>
```

It parses text rows shaped like `C:00000040 32` or a data equivalent, separates
code and data bytes, and writes Rockchip `rkdsp.bin` with magic
`#RKCPDSPFW#`. The repository does not include `coffutil.exe`, a CEVA input
archive, `FwConfig.xml`, instruction tables, or a decoder. Its README says
users must obtain CEVA and Rockchip licenses. No license file is present, so no
source was copied into this project.

## Relevance to DJI firmware

The useful implementation details are limited but concrete:

- code and data are distinct in `coffutil` output;
- code sections are aligned to 128 bits / 16 bytes;
- the Rockchip writer reverses each 16-byte code chunk before storage;
- data sections are not reversed;
- internal/external code and data ranges are represented separately;
- addresses at `0xc0000000+` can be remapped through a 20-bit fake-address mask.

DJI's Pigeon and Sparrow2 DSP images are not Rockchip `rkdsp.bin`; they use the
already recovered typed record container and do not contain the Rockchip magic.
The packager therefore cannot extract, load, or decode the DJI images directly.

## Byte-order experiment

The Rockchip 16-byte reversal prompted an offline comparison against the
checksum-verified G3 DSP type-1 code using the public X1622 compatibility table.
Four candidate representations were tested: current bytes, full reversal of
each 16-byte block, reversal of 16-bit-word order within each block, and byte
swap of each 16-bit word.

Aggregate X1622-label statistics favored the current little-endian halfword
interpretation over full 16-byte reversal:

```text
representation       control-like words   suspicious/undefined labels
current bytes              8651                       16061
full reverse16             1599                       26521
```

Full reversal also removes the strong `SQ.nop` population seen under the
current interpretation. Reversing only halfword order preserves aggregate
counts and cannot establish operation order or packet boundaries. The result is
a compatibility statistic, not proof that X1643 uses X1622 packet semantics.

## Verdict

**Helpful as a format and byte-order sanity check; not a CEVA decoding unlock.**
It does not recover CEVA operands, branches, string references, DSP buffer
writes, RS generation, scrambling, or rate recovery. The project still needs a
validated XC4500/X1643 decoder or a source-derived exact runtime contract.
