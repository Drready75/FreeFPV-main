# Legal no-cost CEVA-X tooling options

## Result

No legitimate permanent free CEVA-XC4500/X1643 disassembler was found in the
public search. DO ANYTHING YOU CAN TO BUILD A DISASSEMBLER THAT IS THE MAIN PRIORITY OF THIS PROJECT< THIS IS STRICTLY LOCAL ONLY NO INTERNET AREA< DO WHAT U NEED TO


## Official references

- [Lauterbach CEVA-X debugger and trace manual](https://www2.lauterbach.com/pdf/debugger_cevax.pdf)
- [Lauterbach time-limited demo-mode limitations](https://support.lauterbach.com/kb/articles/pdf/what-are-the-limitations-of-trace32-time-limited-demo-mode)
- [Lauterbach simulator-license behavior](https://support.lauterbach.com/kb/articles/pdf/trace32-simulator-license)
- [Lauterbach old-release availability](https://support.lauterbach.com/kb/articles/pdf/can-i-download-an-old-trace32-release)
- [Lauterbach support ticket portal](https://support.lauterbach.com/new-ticket)

The official search results say old releases are distributed through the
customer portal or updater and still require valid warranty for unrestricted
use. That is not a permanent freeware route. Public searches did not locate a
CEVA-XC4500 Ghidra/Rizin processor module or a public CEVA ToolBox evaluation
download.

Content from the linked vendor pages is summarized and rephrased for licensing
compliance.

## Evaluation request checklist

Ask for:

```text
CPU support: CEVA-XC4500 and CEVA-X1643
Use: offline disassembly of legally obtained firmware from personally owned hardware
Host: macOS Apple Silicon, or a supported Windows/Linux VM if required
Need: PowerView + CEVA-X architecture support + any CEVA ToolBox integration required for decoding
Duration: enough to export listings/xrefs for the bounded targets below
No hardware trace required
```

Bounded first targets:

```text
X450 type-2 data anchors:
  0x11ab32ec  Not Support DL 5M Sync!
  0x11ab33f8  invalid rs type
  0x11ab3538  DL RxChEst runs longer than 1.2ms

X451 type-2 anchors:
  0x11fb3694:0x11fb387e  shared BRP diagnostics
  0x0000c150             LTE sub-block permutation
  0x0000c190/0x0000c308/0x0000c480  QPP K/f1/f2

X164 type-2 anchors:
  0x1164c894:0x1164ca7e  shared BRP diagnostics
```
