#!/usr/bin/env python3
"""Build an offline CP probe that bit-marks live media code paths."""
from __future__ import annotations
import hashlib, json, shutil, struct, subprocess, tempfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
STOCK=ROOT/'work/vista-stock-cp-20261211T041542Z'
CHUNKS=STOCK/'key-check/TBIE-2018-07'
IMAH=STOCK/'cp.installed.imah'
PARTITION=STOCK/'cp.partition.bin'
TOOL=Path('/Users/sehrawe/Downloads/vista-g3/ref/dji-firmware-tools/dji_imah_fwsig.py')
PYTHON=Path('/Users/sehrawe/Downloads/vista-g3/.venv/bin/python')
BASE=0x10020000; CAVE=0x101969DC; CAVE_SIZE=0x400; ACK=0xFFFC1201
RTOS_SHA='a72090b106b95912f2c63cbda27efe31abf4a8685a17d9da94041a13cad5453b'; PARTITION_SIZE=50331648
# (site, accumulated ack bit, overwritten instruction, replay instruction)
SITES=(
 (0x100822B0,0x01,bytes.fromhex('042002e3'),'movw r2, #0x2004'),
 (0x10082AD8,0x02,bytes.fromhex('042002e3'),'movw r2, #0x2004'),
 (0x1009A9A8,0x04,bytes.fromhex('042002e3'),'movw r2, #0x2004'),
 (0x101722A8,0x08,bytes.fromhex('042002e3'),'movw r2, #0x2004'),
 (0x1002D1F8,0x10,bytes.fromhex('000054e3'),'cmp r4, #0'),
)
def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def branch(src,dst):
 d=dst-(src+8)
 if d%4 or not -(1<<23)<=d//4<(1<<23): raise ValueError('branch range')
 return struct.pack('<I',0xEA000000|((d>>2)&0xffffff))
def run(c,cwd): return subprocess.run(c,cwd=cwd,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
def main():
 out=ROOT/'work/vista-media-activity-probe-20261211T002300Z'
 if out.exists(): raise SystemExit(f'exists: {out}')
 src=(CHUNKS/'cp_RTOS.bin').read_bytes()
 if hashlib.sha256(src).hexdigest()!=RTOS_SHA: raise SystemExit('bad stock RTOS')
 out.mkdir(parents=True)
 for p in CHUNKS.glob('cp_*'):
  if p.suffix in {'.bin','.ini'} or p.name=='cp_head.ini': shutil.copy2(p,out/p.name)
 asm=['.syntax unified','.arm','.text','.global _start',f'.equ ACK, {ACK:#x}','_start:']
 for n,(site,bit,_old,replay) in enumerate(SITES):
  asm += [f'stub_{n}:','    push {r3, r12}','    ldr r3, =ACK','    ldrb r12, [r3]',f'    orr r12, r12, #{bit:#x}','    strb r12, [r3]','    pop {r3, r12}',f'    {replay}',f'    b {site+4:#x}']
 asm += ['.ltorg','']
 (out/'activity_probe.S').write_text('\n'.join(asm))
 obj,elf,raw=out/'probe.o',out/'probe.elf',out/'probe.bin'
 logs=[]
 for i,cmd in enumerate((['arm-none-eabi-as','-march=armv7-a','-o',str(obj),'activity_probe.S'],['arm-none-eabi-ld','-Ttext',hex(CAVE),'-e','_start','-o',str(elf),str(obj)],['arm-none-eabi-objcopy','-O','binary',str(elf),str(raw)],['arm-none-eabi-objdump','-D',str(elf)])):
  r=run(cmd,out); logs.append('$ '+' '.join(cmd)+'\n'+r.stdout)
  if r.returncode: (out/'build.log').write_text('\n\n'.join(logs));raise SystemExit('toolchain failed')
  if i==3:(out/'disassembly.txt').write_text(r.stdout)
 (out/'build.log').write_text('\n\n'.join(logs))
 stub=raw.read_bytes()
 if not stub or len(stub)>CAVE_SIZE:raise SystemExit('bad cave size')
 patched=bytearray(src);cave=CAVE-BASE;patched[cave:cave+len(stub)]=stub
 for n,(site,_bit,old,_replay) in enumerate(SITES):
  off=site-BASE
  if patched[off:off+4]!=old:raise SystemExit(f'bad instruction {site:#x}')
  # Stub size is 32 bytes, with one shared literal after all stubs.
  patched[off:off+4]=branch(site,CAVE+n*32)
 changed=[i for i,(a,b) in enumerate(zip(src,patched)) if a!=b]; allow=set(range(cave,cave+len(stub)))
 for site,*_ in SITES:allow.update(range(site-BASE,site-BASE+4))
 if any(i not in allow for i in changed):raise SystemExit('unexpected delta')
 rtos=out/'cp_RTOS.bin';rtos.write_bytes(patched)
 image=out/'cp.activity-probe.imah';r=run([str(PYTHON),str(TOOL),'-k','PRAK-2017-08','-k','TBIE-2018-07','-s','-m','cp','-i',str(image)],out);(out/'repack.log').write_text(r.stdout)
 if r.returncode==0 or 'has no private part' not in r.stdout:raise SystemExit('unexpected signing')
 stock=IMAH.read_bytes();candidate=bytearray(image.read_bytes());h,s=struct.unpack_from('<II',stock,16)
 if (h,s)!=(512,256) or len(candidate)!=len(stock):raise SystemExit('bad layout')
 candidate[h:h+s]=stock[h:h+s];image.write_bytes(candidate)
 part=out/'cp.activity-probe.partition.bin';part.write_bytes(candidate+bytes(PARTITION_SIZE-len(candidate)))
 with tempfile.TemporaryDirectory(prefix='activity-check-') as t:
  sig=Path(t)/'cp.sig';sig.write_bytes(candidate);r=run([str(PYTHON),str(TOOL),'-vv','-f','-k','PRAK-2017-08','-k','TBIE-2018-07','-u','-i',str(sig)],Path(t));(out/'offline-verify.log').write_text(r.stdout)
  if r.returncode or 'Encrypted data checksum' not in r.stdout or 'Decrypted chunks checksum' not in r.stdout or (Path(t)/'cp_RTOS.bin').read_bytes()!=patched:raise SystemExit('offline check failed')
 manifest={'ack_address':hex(ACK),'bits':[{'site':hex(a),'bit':hex(b)} for a,b,*_ in SITES],'stub_bytes':len(stub),'patched_partition_sha256':sha(part),'patched_rtos_sha256':sha(rtos),'stock_partition_sha256':sha(PARTITION)}
 (out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n');print(out);print(json.dumps(manifest,indent=2))
if __name__=='__main__':main()
