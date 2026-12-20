"""Compare verified Vista TB boundaries with the media-capable G3 MAC readers, offline.

Start at the stock packet wrappers, before the in-place hardware job and RLC
completion. The radio mode and status are fixtures. No G3 SDU class or live
session is supplied. The result applies to direct byte input in the two orders.
"""
import argparse
import json
from pathlib import Path
import struct
import subprocess

from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_MODE_MCLASS, UC_MODE_THUMB,
                     UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_SP)

from lab.scripts.inspect_vista_media import REVERSE, channel_records
from tools.verify_g3_cp_loaded import DEFAULT_DIR, ROOT, require_instruction, sha256, verify
from tools.verify_tbs_map import require


CAPTURES = ROOT / 'work/g3-upper8-k5565lmp'
HASHES = {'01.iq': 'ee73d25f061146bdf54557a10e5e884b6da96c49c096042794f6f88fa909f60a',
          '02.iq': '4e3af6c3d6c52588e75b8b9ef5b1f9d77a6a2ae515e04fc570de9ecffed17d3d'}
RECORD_HASH = 'a8d3db328dfae383f2d547b3c55794f3d978cbc44746ad0d7dc414c61ca6909a'
TABLE, COUNTED, COUNTED_MODE0 = 0x23938, 0x23aa8, 0x23f74
# Private emulator addresses. The stock wrapper makes its own header copy.
BASE = 0x30000000
INPUT = BASE + 0x1000
SOURCE_DESCRIPTOR, CONTEXT, FIELDS, ARENA = BASE + 0x7000, BASE + 0x7100, BASE + 0x7200, BASE + 0x8000
RADIO_INSTANCE, STATUS = BASE + 0x7400, BASE + 0x7500
STACK, STOP = BASE + 0xe000, BASE + 0xf000


def dispatch(cp):
    """Separate descriptor type from completed-node class on every 0x0905 reader branch."""
    def table(address):
        pointer, = struct.unpack_from('<I', cp, address)
        return struct.unpack_from('<III', cp, pointer)

    require(table(0x2245c) == (0x21a31, 0x219af, 0x219af), 'unexpected direct-source parser table')
    require(table(0x22514) == (COUNTED_MODE0 | 1, COUNTED | 1, COUNTED | 1), 'unexpected header-copy parser table')
    for address, op, operands in (
        (0x21a44, 'bl', '#0x23c40'), (0x219c4, 'b.w', '#0x23938'), (0x22416, 'blx', 'r3'),
        (0x224d0, 'blx', 'r3'), (0x23e8a, 'movs', 'r1, #0xf'), (0x23e8c, 'strb', '[r0, #0xc]'),
        (0x23ee8, 'mov.w', 'r8, #0xe'), (0x23f00, 'strb.w', '[r3, #0xc]'),
        (0x215f6, 'movs', 'r0, #0xc'), (0x215f8, 'strb', '[r4, #1]'),
        (0x21610, 'ubfx', 'r1, r1, #3, #3'), (0x21616, 'beq', '#0x2164c'),
        (0x21618, 'ldrb', 'r1, [r3, r1]'), (0x2161a, 'strb', '[r4, #1]'), (0x2164c, 'movs', 'r1, #9'),
        (0x2214e, 'bl', '#0x214c0'), (0x2224a, 'bl', '#0x21080'),
        (0x210d8, 'bne', '#0x21162'), (0x210de, 'bl', '#0x1c08a'),
        (0x1c090, 'cmp', 'r0, #2'), (0x1c094, 'cmp', 'r0, #3'),
        (0x210e6, 'ldrb', '[r5, #8]'), (0x21162, 'ldrh', '[r5, #4]'),
        (0x66c88, 'bl', '#0x634c0'), (0x66c8e, 'bl', '#0xde58'), (0x66c96, 'bl', '#0x17b6c'),
        (0xde58, 'add.w', 'r2, r0, r0, lsl #2'), (0xde5e, 'add.w', 'r0, r2, r0, lsl #6'),
        (0xde62, 'add.w', 'r0, r1, r0, lsl #2'), (0x17b74, 'str', 'r4, [r0, #0x18]'),
        (0x14538, 'ldr', 'r0, [r0, #0x18]'), (0x66c1a, 'movs', 'r1, #0'), (0x66c1e, 'bl', '#0x634c0'),
        (0x66c40, 'movs', 'r1, #0'), (0x66c44, 'bl', '#0x634c0'),
        # The HLC handler and the pre-RLC predicate use the same radio attachment.
        (0x1d54e, 'bl', '#0x6206c'), (0x62070, 'bl', '#0x14532'), (0x62076, 'mov', 'r4, r0'),
        (0x62090, 'movs', 'r1, #1'), (0x62094, 'strb', 'r1, [r4]'),
        (0x6209a, 'movs', 'r1, #0'), (0x6209c, 'strb', 'r1, [r4, #4]'),
        (0x24180, 'bl', '#0x14532'), (0x24184, 'bl', '#0x100d4'),
        (0x100da, 'bl', '#0x61c80'), (0x61c80, 'ldrb', 'r0, [r0]'),
        (0x100ea, 'bl', '#0x61ca6'), (0x61ca6, 'ldrb', 'r0, [r0, #4]'),
    ):
        require_instruction(cp, address, op, operands)
    targets = [0x21504 + 2 * offset for offset in cp[0x21504:0x21514]]
    require([targets[k] for k in (10, 13, 14, 15)] == [0x215f4, 0x21514, 0x2160c, 0x215f4],
            'unexpected descriptor-type table')
    lookup, = struct.unpack_from('<I', cp, 0x216bc)
    classes = list(cp[lookup:lookup + 7]) + [9]  # index 7 takes an immediate value
    require(classes == [9, 10, 11, 12, 13, 14, 3, 9], 'unexpected type-14 SDU classes')
    return {'type_14_classes_by_field': classes, 'types_10_and_15_class': 12,
            'status_object_storage': 'fixed slot, stride 0x114 per radio; attached by HLC setup',
            'readers_with_only_types_14_or_15': ['0x22518', '0x23c40']}


def parse(cp, entry, payload, status_flags=(0, 0)):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_MCLASS | UC_MODE_THUMB)
    cpu.mem_map(0, (len(cp) + 4095) & ~4095, UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(0, cp)
    cpu.mem_map(0x20000000, 0x70000, UC_PROT_READ | UC_PROT_WRITE)
    cpu.mem_map(BASE, 0x10000, UC_PROT_READ | UC_PROT_WRITE)
    cpu.mem_write(INPUT, payload)
    cpu.mem_write(SOURCE_DESCRIPTOR, struct.pack('<IH', INPUT, len(payload)))
    cpu.mem_write(RADIO_INSTANCE + 8, bytes([int(entry != COUNTED_MODE0)]))
    cpu.mem_write(RADIO_INSTANCE + 0x18, struct.pack('<I', STATUS))
    cpu.mem_write(STATUS, bytes([status_flags[0], 0, 0, 0, status_flags[1]]))
    allocations = []
    entered = []
    reader_status = []
    hardware_requests = []
    status_checks = []

    def check_span(uc, access, address, size, value, end):
        require(address + size <= end, 'reader needs bytes outside the supplied packet')

    cpu.hook_add(UC_HOOK_MEM_READ, check_span, user_data=INPUT+len(payload), begin=INPUT, end=INPUT+0x4fff)

    def call(address, *args):
        for reg, value in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2), args):
            cpu.reg_write(reg, value)
        cpu.reg_write(UC_ARM_REG_SP, STACK)
        cpu.reg_write(UC_ARM_REG_LR, STOP | 1)
        cpu.emu_start(address | 1, STOP, count=20000)
        require(cpu.reg_read(UC_ARM_REG_PC) in (STOP, 0x1eb44), 'reader did not return or reach the in-place job')
        return cpu.reg_read(UC_ARM_REG_R0)

    def external(uc, address, size, user_data):
        value = 0
        if address == 0x10e2:  # one array of 16-byte packet descriptors
            length = uc.reg_read(UC_ARM_REG_R1)
            require(not allocations and length <= 255 * 16 and length % 16 == 0, 'unexpected allocation')
            allocations.append(length)
            value = ARENA
        elif address == 0xdcd8:
            value = RADIO_INSTANCE  # private normal-mode and two-flag fixture, no live state
        elif address == 0x24188:
            status_checks.append(uc.reg_read(UC_ARM_REG_R0))
            return
        elif address == 0x10150:
            value = BASE + 0x7300  # private zero timing state for 0x20cda
        elif address == entry:
            entered.append(address)
            return
        elif address in (0x22418, 0x224d2):
            reader_status.append(uc.reg_read(UC_ARM_REG_R0))
            return
        elif address == 0x1eb44:
            job = uc.reg_read(UC_ARM_REG_R2)
            src, dst = struct.unpack('<II', uc.mem_read(job, 8))
            first, second, length = struct.unpack('<HHH', uc.mem_read(job + 0x24, 6))
            require(src == dst == INPUT, 'expected an in-place operation on the original packet')
            hardware_requests.append({'base_offset': src-INPUT, 'in_place': True, 'length': length,
                                      'boundary_fields': [first, second], 'executed': False})
            uc.emu_stop()  # No peripheral or invented post-job packet bytes.
            return
        # Other external services: diagnostics, receiver-status accounting, instance lookup.
        uc.reg_write(UC_ARM_REG_R0, value)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    for address in (0x10e2, 0x330a, 0x3358, 0x24574, 0xdcd8, 0x24188, 0x10150,
                    entry, 0x22418, 0x224d2, 0x1eb44):
        cpu.hook_add(UC_HOOK_CODE, external, begin=address, end=address)
    wrapper = 0x223c4 if entry == TABLE else 0x22460
    call(wrapper, SOURCE_DESCRIPTOR, CONTEXT)
    require(entered == [entry] and len(reader_status) == 1, 'wrapper did not dispatch its packet reader')
    rc, = reader_status
    spans = []
    if rc == 0:
        n = cpu.mem_read(CONTEXT + 4, 1)[0]
        require(allocations == [16 * n], 'descriptor count differs from allocated size')
        for i in range(n):
            desc = ARENA + 16 * i
            header, start, length = struct.unpack('<IIH', cpu.mem_read(desc, 10))
            require(INPUT <= header < INPUT + len(payload) and INPUT <= start <= INPUT + len(payload) - length,
                    'descriptor does not identify a complete range in the supplied packet')
            cpu.mem_write(FIELDS, bytes(28))
            # Inspect the descriptor using the unmodified bytes at the submission
            # boundary. Its type and extents precede any hardware output.
            valid = call(0x214c0, CONTEXT, desc, FIELDS)
            require(valid == 1, 'packet reader and descriptor fields disagree')
            kind, cls, _, _, seq, checked_length = struct.unpack('<4B2H', cpu.mem_read(FIELDS, 8))
            if entry == COUNTED_MODE0 and kind not in (2, 3):
                seq = cpu.mem_read(FIELDS + 8, 1)[0]  # constructor uses the short sequence for these types
            frag, final = cpu.mem_read(FIELDS + 12, 2)
            require(checked_length == length, 'descriptor length changed')
            spans.append(dict(type=kind, sdu_class=cls, sequence=seq, fragment=frag, final=bool(final),
                              header_offset=header-INPUT, payload_offset=start-INPUT, length=length))
    return {'wrapper': hex(wrapper), 'reader': hex(entry), 'return_code': rc, 'spans': spans,
            'test_status_flags': list(status_flags) if status_checks else None,
            'status_observed_at_test': status_checks[0] if status_checks else None,
            'hardware_request': hardware_requests[0] if hardware_requests else None}


def native_controls(cp):
    # Native header-table and counted-header forms with inert payload. The
    # controls are parser inputs only; they have no radio framing or session.
    type0 = ((32 << 4) | (37 << 18) | (1 << 34)).to_bytes(5, 'little')
    type2 = (2 | (31 << 6) | (37 << 18) | (1 << 32)).to_bytes(5, 'little')
    result = []
    for entry, header, padding, start, cls in (
        (TABLE, bytes([0, 12, 0, 0, 0, 0]) + struct.pack('<HBBH', 37, 128, 6 << 3, 32), 4, 12, 6),
        (COUNTED, b'\x10\x00' + type0, 4, 7, 1),
        (COUNTED_MODE0, b'\x00\x12\x00' + type2, 1, 8, 1),
    ):
        payload = (header + bytes(range(32)) + bytes(padding)).ljust(300, b'\0')
        parsed = parse(cp, entry, payload)
        span, = parsed['spans']
        require((span['sdu_class'], span['sequence'], span['payload_offset'], span['length']) ==
                (cls, 37, start, 32), 'native positive control failed')
        result.append(parsed)
    return result


def snapshot(cp, receiver, path, second_slot=False):
    digest = sha256(path.read_bytes())
    require(digest == HASHES[path.name], 'unexpected RF capture')
    pilot = ['--second-slot-pilot'] if second_slot else []
    run = subprocess.run([receiver, '--upper8', *pilot, '--fmt', 's2', '--block-status', '--mac', path],
                         check=True, capture_output=True, text=True)
    messages = [json.loads(s) for s in run.stdout.splitlines()]
    checks = [json.loads(s) for s in run.stderr.splitlines() if s.startswith('{')]
    blocks = {(r['sample'], r['side'], r['mcs']): r for r in checks}
    records = {s['sequence']: body for s, body in channel_records(messages, blocks)}
    if path.name == '02.iq':
        require(records.get(44774) and sha256(records[44774]) == RECORD_HASH, 'expected complete Vista record')
    transmissions = []
    for p in messages:
        if 'payload_hex' not in p:
            continue
        key = p['sample'], p['side'], p['mcs']
        b = blocks[key]
        n = {16: 4, 17: 5, 20: 5, 22: 6}[p['mcs']]
        require(p['crc24a'] is True and (b['blocks'], b['crc24b_mask'], b['complete']) == (n, 2**n - 1, True),
                'CRC evidence missing from transport')
        raw = bytes.fromhex(p['payload_hex'])
        fragments = [r for r in messages if r.get('kind') == 'mac_fragment' and r['channel'] == 1 and
                     r['transport_verified'] and (r['sample'], r['side'], r['mcs']) == key]
        expected = {(r['header_offset'] + 6, r['declared'], r['sequence'], r['fragment'], r['final']) for r in fragments}
        views = {}
        for name, data in [('vista_mac_bytes', raw.translate(REVERSE)), ('phy_output_bytes', raw)]:
            results = [parse(cp, entry, data) for entry in (TABLE, COUNTED, COUNTED_MODE0)]
            if results[-1]['status_observed_at_test'] is not None:
                for bits in ((0, 1), (1, 0), (1, 1)):
                    results.append(parse(cp, COUNTED_MODE0, data, status_flags=bits))
            for r in results:
                r['matching_vista_fragments'] = sum(
                    (s['payload_offset'], s['length'], s['sequence'], s['fragment'], s['final']) in expected
                    for s in r['spans'] if s['sdu_class'] in (1, 6))
            views[name] = results
        transmissions.append({'sample': p['sample'], 'side': p['side'], 'mcs': p['mcs'], 'rv': b['rv'],
                              'transport_sha256': sha256(raw), 'crc24b_passed': n, 'crc24a_passed': True,
                              'vista_fragments': [{'payload_offset': off, 'length': length, 'sequence': seq,
                                                   'fragment': idx, 'final': final}
                                                  for off, length, seq, idx, final in sorted(expected)], 'views': views})
    return {'source': path.name, 'sha256': digest, 'transmissions': transmissions}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cp-directory', type=Path, default=DEFAULT_DIR)
    parser.add_argument('--captures', type=Path, default=CAPTURES)
    parser.add_argument('--receiver', type=Path, default=ROOT/'work/native-vista/vista_iq_replay_host')
    parser.add_argument('--second-slot-pilot', action='store_true',
                        help='use the second pilot for 02.iq and check its four transmissions against the G3 receipt')
    args = parser.parse_args()
    verify(args.cp_directory)
    image = (args.cp_directory/'cp_BLLK.bin').read_bytes()
    captures = [snapshot(image, args.receiver, args.captures/n, args.second_slot_pilot and n == '02.iq') for n in HASHES]
    physical = json.loads((ROOT/'work/g3-stock-media-elf-zcmywomx/physical-compact-results.json').read_bytes())
    for capture, receipt in zip(captures, physical, strict=True):
        if args.second_slot_pilot and capture['source'] == '02.iq':
            second = json.loads((ROOT/'work/g3-second-pilot-dbdluzal/result.json').read_bytes())
            full, = (r for r in second['runs'] if r['view'] == 'full')
            expected = [(p['sample'], p['mcs'], p['rv'], p['sha256']) for p in full['packets']]
            actual = [(t['sample'], t['mcs'], t['rv'], t['transport_sha256']) for t in capture['transmissions']]
            require(capture['sha256'] == second['source_sha256'] and actual == expected,
                    'second-slot transports differ from the physical G3 replay')
            capture['reference_pilot'] = 'second slot'
            continue
        require(capture['sha256'] == receipt['source_sha256'] and receipt['packet_hashes'] ==
                [t['transport_sha256'] for t in capture['transmissions']], 'transports differ from physical G3 replay')
    print(json.dumps({'scope': __doc__.strip(), 'cp_sha256': sha256(image), 'dispatch': dispatch(image),
                      'native_controls': native_controls(image), 'captures': captures}, indent=2))
