"""Read a bounded Vista stock diagnostic sample. Save only aggregate counts on the host.

No configuration, file creation, or log controls on the air unit. Each sample
reads the last eight complete 4 KiB pages of the active regular CPARM log. The
on-device filter emits only counts for named events, never raw records or text.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import time

from tools.run_g3_iq_matrix import utc_now


# Source: verify_pigeon_phy_control + the argument count at each cp_RTOS
# logger call. Match both event ID and argument byte length. A positive count
# labels a candidate compact trace event, not an RF transmission or a frame.
EVENTS = {0x507E: 8, 0x5060: 10, 0x5067: 4, 0x5068: 10, 0x50DC: 14, 0x503A: 20}
LOG_DIR = '/blackbox/system/cp/sdrsdump'
PAGES = 8


def shell(transport: int, command: str, product: str) -> str:
    if product not in ('pigeon_wm150_tiny', 'pigeon_wm150_gls'):
        raise ValueError('not a supported Pigeon device')
    guarded = f'test "$(getprop ro.product.device)" = {product} || exit 23; ' + command
    result = subprocess.run(['adb', '-t', str(transport), 'shell', guarded], capture_output=True,
                            text=True, timeout=10)
    if result.returncode:
        raise RuntimeError(f'{product} read failed (exit {result.returncode})')
    return result.stdout.replace('\r', '').strip()


def counter_filter() -> str:
    declarations = '; '.join(f'allowed[{tag}]={size}' for tag, size in EVENTS.items())
    return 'BEGIN {' + declarations + r'''}
function word(i) {return b[i]+256*b[i+1]}
function marker(i) {return b[i]==245 && b[i+1]==100}
{for (i=1;i<=NF;i++) b[++n]=$i+0}
END {
  for (p=1;p+14<=n;) {
    len=word(p+2); nextp=p+len
    if (!marker(p) || len<14 || nextp+3>n || !marker(nextp)) {p++;continue}
    frames++; body=p+14; id=word(body)
    if (len>=18 && (id in allowed) && word(body+2)==allowed[id] && len==18+allowed[id]) hits[id]++
    if (len>=16 && word(body)==3595) {
      ascii_records++; text=""
      for (j=body+2;j<nextp;j++) {
        v=b[j]; if (v>=32 && v<127) text=text sprintf("%c",v); else text=text " "
      }
      if (index(text,"FMWK=>frame ready status: enc_nSlc=")) enc_ready++
      if (index(text,"FMWK=>hardware encode one frame: start")) enc_start++
      if (match(text,/FMWK=>enc_frm_idx=[0-9]+, frm_len=[0-9]+/)) {
        pair=substr(text,RSTART,RLENGTH); split(pair,a,","); sub(/.*=/,"",a[1]); sub(/.*=/,"",a[2]);
        if (!enc_count) enc_first=a[1]+0; enc_last=a[1]+0; enc_bytes+=a[2]+0; enc_count++
      }
      if (match(text,/FMWK=>wl_codec_venc_end: update share ram: frm_idx [0-9]+, frm_isI [0-9]+, frm_len: [0-9]+/)) {
        pair=substr(text,RSTART,RLENGTH); split(pair,a,","); sub(/.* /,"",a[1]); sub(/.* /,"",a[3]);
        if (!pub_count) pub_first=a[1]+0; pub_last=a[1]+0; pub_bytes+=a[3]+0; pub_count++
        if (match(text,/, tgt_len: [0-9]+, enc_rate: [0-9]+,/)) {
          pair=substr(text,RSTART+2,RLENGTH-3); split(pair,a,", "); sub(/.* /,"",a[1]); sub(/.* /,"",a[2]);
          target_total+=a[1]+0; rate=a[2]+0;
          if (!settings || rate<rate_min) rate_min=rate;
          if (!settings || rate>rate_max) rate_max=rate;
          settings++
        }
      }
      if (index(text,"DlMcs") || index(text,"DlMCS") || index(text,"DlTpt") || index(text,"dschNum")) dl_fields++
      if (index(text,"VDEC_DIAG=>FRAME HEADER(frm_idx:")) dec_header++
      if (index(text,"VDEC_DIAG=>FRAME TAIL(frm_idx:")) dec_tail++
      if (index(text,"VDEC_DIAG=>Decoded Frames:")) decode_report++
      if (index(text,"FMWK=>wl_codec_vdec_alp_ps_WM240:")) dec_alp++
      if (index(text,"Not in connet status, discard the prio3 data!")) prio_drop++
    }
    p=nextp
  }
  print "bytes",n+0; print "framed",frames+0; print "ascii_records",ascii_records+0
  print "encoder_ready",enc_ready+0; print "encoder_start",enc_start+0
  print "encoder_frames",enc_count+0; print "encoder_bytes",enc_bytes+0
  if (enc_count) {print "encoder_first_index",enc_first; print "encoder_last_index",enc_last}
  print "shared_frame_updates",pub_count+0; print "shared_frame_bytes",pub_bytes+0
  if (pub_count) {print "shared_first_index",pub_first; print "shared_last_index",pub_last}
  if (settings) {print "settings_count",settings; print "target_len_sum",target_total; print "enc_rate_min",rate_min; print "enc_rate_max",rate_max}
  print "dl_text",dl_fields+0; print "prio3_drop",prio_drop+0
  print "vdec_header",dec_header+0; print "vdec_tail",dec_tail+0
  print "vdec_report",decode_report+0; print "vdec_alp",dec_alp+0
  for (id in allowed) print "event_" id,hits[id]+0
}'''


def stats(transport: int, index: int, product: str) -> tuple[int, int]:
    output = shell(transport, f"busybox stat -c '%i %s' {LOG_DIR}/dji_CPARM0_{index}.log", product)
    inode, size = output.split()
    return int(inode), int(size)


def current_index(transport: int, product: str) -> int:
    value = shell(transport, f'busybox head -c 8 {LOG_DIR}/dji_CPARM0.cfg', product)
    if value not in ('0', '1', '2', '3'):
        raise ValueError('unexpected CPARM log index')
    return int(value)


def cursor(transport: int, product: str) -> tuple[int, int, int]:
    index = current_index(transport, product)
    return index, *stats(transport, index, product)


def observe(transport: int, product: str, after: tuple[int, int, int]) -> dict:
    start = utc_now()
    deadline = time.monotonic() + 5
    while True:
        index, inode, size = cursor(transport, product)
        page = size // 4096 - PAGES
        if page >= 0 and ((index, inode) != after[:2] or page * 4096 >= after[2]):
            break
        if time.monotonic() >= deadline:
            return dict(start_utc=start, end_utc=utc_now(), status='no fresh complete window')
        time.sleep(.25)
    command = (f'busybox dd if={LOG_DIR}/dji_CPARM0_{index}.log bs=4096 skip={page} count={PAGES} 2>/dev/null'
               f' | busybox od -An -v -tu1 | busybox awk {shlex.quote(counter_filter())}')
    output = shell(transport, command, product)
    fields = {key: int(num) for key, num in (line.split() for line in output.splitlines())}
    if fields.get('bytes') != PAGES * 4096 or not fields.get('framed'):
        raise ValueError('short sample or no confirmed CPARM record boundaries')
    last_index, last_inode, last_size = cursor(transport, product)
    if last_index != index or inode != last_inode or last_size < size:
        return dict(start_utc=start, end_utc=utc_now(), status='log rotated; sample discarded')
    return dict(start_utc=start, end_utc=utc_now(), index=index, inode=inode, byte_start=page*4096,
                byte_end=(page+PAGES)*4096, fields=fields)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    device = parser.add_mutually_exclusive_group(required=True)
    device.add_argument('--vista', type=int, help='current Vista ADB transport ID')
    device.add_argument('--v1', type=int, help='current V1 ADB transport ID')
    parser.add_argument('--stage', required=True, choices=('linked', 'v1-off', 'cold-start-v1-off'))
    parser.add_argument('--output', required=True, type=Path, help='new host JSON file')
    args = parser.parse_args()
    product, transport = ('pigeon_wm150_tiny', args.vista) if args.v1 is None else ('pigeon_wm150_gls', args.v1)
    if args.v1 is not None and args.stage != 'linked':
        parser.error('cannot observe a powered-off V1')
    samples = []
    after = cursor(transport, product)
    for _ in range(4):
        s = observe(transport, product, after)
        samples.append(s)
        if 'fields' in s:
            after = (s['index'], s['inode'], s['byte_end'])
        elif s['status'] == 'no fresh complete window':
            break
        if sum('fields' in sample for sample in samples) == 3:
            break
    result = {'stage': args.stage, 'samples': samples, 'product': product,
              'source': 'CPARM diagnostic log', 'raw_iq': False}
    with args.output.open('x') as f:
        json.dump(result, f, indent=2)
        f.write('\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
