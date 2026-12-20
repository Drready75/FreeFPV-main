"""Offline framing control for one compiled Pigeon CP branch and the Vista AP sender.

Exercise the MAC prefix writer and the active stream callback on synthetic clear
slot bodies. The completed ring slot is a fixture; no codec transform is run.
Give its output to the archived AP's payload-selection and send-argument code.
No radio, cipher, live device, network, or actual V1 USB stream participates.
"""
import hashlib
import json
import struct

from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_MODE_THUMB
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R4, UC_ARM_REG_R5,
                               UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_R8,
                               UC_ARM_REG_R9, UC_ARM_REG_R10, UC_ARM_REG_R11,
                               UC_ARM_REG_SP, UC_ARM_REG_PC)

from tools.verify_dji_shuttle_rndis import (CP_BASE, DEFAULT_AP, DEFAULT_CP, ElfImage,
                                           RawImage, require, verify_ap, verify_cp)


# All data addresses are private fixture locations. Only ROM instructions and
# the local constants adjacent to them are copied from the two archived files.
SCRATCH = 0x30000000
CTX, PKT, INPUT, DESC, CLAIM = (SCRATCH + off for off in (0x100, 0x1000, 0x2000, 0x3000, 0x3100))
NODE, FRAGMENT, RING_DESC = SCRATCH + 0x4000, SCRATCH + 0x4100, SCRATCH + 0x4200
STACK = SCRATCH + 0xe000


def registers(cpu, values):
    for reg, value in values.items():
        cpu.reg_write(reg, value)


def run_to(cpu, start, end, limit=20000):
    cpu.emu_start(start, end, count=limit)
    require(cpu.reg_read(UC_ARM_REG_PC) == end, f'control did not reach {end:#x}')


def packetize(cp, parts, local_sequence, first_mac_sequence, *, wait_for_sps=False):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(SCRATCH, 0x10000)
    for base in (0x10029000, 0x1002d000, 0x10139000, 0x1014c000, 0x1014d000, 0x1017c000, 0x101ab000):
        cpu.mem_map(base, 0x1000)
        cpu.mem_write(base, cp.read(base, 0x1000))
    cpu.mem_write(CTX + 4, struct.pack('<I', 1))  # bridge descriptor present; second wrapper disabled
    cpu.mem_write(CTX + 0x1c, struct.pack('<I', int(wait_for_sps)))
    cpu.mem_write(CTX + 0x20, struct.pack('<I', local_sequence))
    # The active stream pointer comes from a PC-relative literal in the CP.
    active_ptr, = struct.unpack('<I', cp.read(0x10139b98 + 8 + 0x15c, 4))
    cpu.mem_map(active_ptr & ~4095, 4096)
    cpu.mem_write(active_ptr, struct.pack('<I', CTX))
    published = []
    prefixes = []
    events = []

    def service(uc, address, size, unused):
        arg = uc.reg_read(UC_ARM_REG_R1)
        if address == 0x10154850:  # return a private staging slot
            uc.mem_write(arg, struct.pack('<I', PKT))
        elif address == 0x1015499c:  # publish only the valid extent
            base, length = struct.unpack('<II', uc.mem_read(arg, 8))
            require(base == PKT and 128 < length < 4096, 'unexpected fixture publication')
            published.append(bytes(uc.mem_read(base, length)))
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    # Pool operations, locks and the diagnostic logger are inert. The stock
    # fragment copies, header stores and final length computation run normally.
    services = (0x10154850, 0x1015499c, 0x10143310, 0x101433b8, 0x100227a8)
    for base in {site & ~4095 for site in services}:
        cpu.mem_map(base, 4096)
    for site in services:
        cpu.hook_add(UC_HOOK_CODE, service, begin=site, end=site)
    for i, part in enumerate(parts):
        before = len(published)
        sequence = (first_mac_sequence + i) & 0xffff
        cpu.mem_write(NODE + 4, struct.pack('<IH', FRAGMENT, sequence))
        cpu.mem_write(FRAGMENT + 0x10, struct.pack('<I', INPUT + 8))
        cpu.mem_write(FRAGMENT + 0x18, struct.pack('<I', len(part)))
        cpu.mem_write(INPUT, bytes(8) + part)
        cpu.reg_write(UC_ARM_REG_R5, NODE)
        run_to(cpu, 0x10029e08, 0x10029e48)
        slot, = struct.unpack('<I', cpu.mem_read(FRAGMENT + 0x10, 4))
        total, = struct.unpack('<I', cpu.mem_read(FRAGMENT + 0x18, 4))
        require((slot, total) == (INPUT, len(part) + 8), 'unexpected local prefix extent')
        prefix = bytes(cpu.mem_read(slot, 8))
        require(prefix[:2] == bytes((0xff, sequence & 255)), 'unexpected local prefix marker/sequence')
        prefixes.append(prefix[:2].hex())

        # Supply the completed clear slot. Run the stock publication length
        # calculation, then the stream-enabled release branch through its BL.
        cpu.reg_write(UC_ARM_REG_R6, total)
        run_to(cpu, 0x1002d4f0, 0x1002d4f8)
        count = cpu.reg_read(UC_ARM_REG_R0)
        require(count == len(part), 'unexpected published length')
        cpu.mem_write(RING_DESC, struct.pack('<4I', slot, 0, 0, count))
        registers(cpu, {UC_ARM_REG_R4: RING_DESC, UC_ARM_REG_SP: STACK})
        run_to(cpu, 0x10139b8c, 0x10139ba8)
        require(cpu.reg_read(UC_ARM_REG_R0) == 0, 'stock stream callback did not succeed')
        require(len(published) - before in (0, 1), 'unexpected publication count')
        if len(published) > before:
            events.append(published[-1])
            # Model prompt delivery to the worker; run its actual state update.
            registers(cpu, {UC_ARM_REG_R4: CTX, UC_ARM_REG_R6: PKT})
            run_to(cpu, 0x1014cefc, 0x1014cf10)
        else:
            events.append(None)
    return events, prefixes


def send_arguments(ap, packet):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
    cpu.mem_map(SCRATCH, 0x10000)
    for base in (0x4000, 0x10000):
        cpu.mem_map(base, 4096)
        cpu.mem_write(base, ap.read(base, 4096))
    cpu.mem_write(PKT, packet)
    # Start after the valid mapped-packet checks and descriptor memset. Stop
    # once the descriptor is populated. Do not emulate an ioctl or mmap.
    registers(cpu, {UC_ARM_REG_R7: DESC, UC_ARM_REG_R8: CLAIM, UC_ARM_REG_R9: PKT,
                    UC_ARM_REG_R11: PKT, UC_ARM_REG_R6: len(packet), UC_ARM_REG_R5: 0})
    cpu.emu_start(0x4d53, 0x4d7c, count=40)
    require(cpu.reg_read(UC_ARM_REG_PC) == 0x4d7c, 'AP descriptor construction did not finish')
    # Exercise the ordinary send call site after startup filtering, stopping
    # before sendto. Only its payload pointer and count are observed.
    registers(cpu, {UC_ARM_REG_R5: DESC, UC_ARM_REG_R6: CTX, UC_ARM_REG_SP: STACK,
                    UC_ARM_REG_R8: STACK + 0x14, UC_ARM_REG_R10: 16})
    cpu.emu_start(0x1096d, 0x10984, count=32)
    require(cpu.reg_read(UC_ARM_REG_PC) == 0x10984, 'AP did not reach the normal send call')
    pointer, length = cpu.reg_read(UC_ARM_REG_R1), cpu.reg_read(UC_ARM_REG_R2)
    require(PKT <= pointer and pointer + length <= PKT + len(packet), 'AP span outside CP publication')
    return bytes(cpu.mem_read(pointer, length))


def verify_metadata():
    cp = RawImage(DEFAULT_CP, CP_BASE)
    ap = ElfImage(DEFAULT_AP)
    try:
        cp_identity, ap_identity = verify_cp(cp), verify_ap(ap)
        # Verify the normal static call sites around the separate replay slices.
        for site, dest in ((0x1002d1b4, 0x10029dec), (0x1002d4f8, 0x1008b384),
                           (0x10136c18, 0x10139b50), (0x10139ba4, 0x1014d420)):
            displacement = (dest - site - 8) // 4
            require(cp.read(site, 4) == struct.pack('<I', 0xeb000000 | (displacement & 0xffffff)),
                    f'ground media call changed at {site:#x}')
        tag = bytes.fromhex('47 34 12 00 08 00 00 01')
        units = [b'\0\0\0\1\x61' + text for text in (b'alpha', b'bravo', b'charlie')]
        body = b''.join(units)
        tail = struct.pack('<II', sum(body), len(body))
        pieces = [tag + units[0], units[1], units[2] + tail]
        whole = b''.join(pieces)
        cases = {
            'one_input': ([whole], 7, 0x51a6),
            'split_after_first': ([pieces[0], pieces[1] + pieces[2]], 7, 0x51a6),
            'split_after_second': ([pieces[0] + pieces[1], pieces[2]], 7, 0x51a6),
            'three_inputs': (pieces, 7, 0x51a6),
            'different_mac_low_byte': ([whole], 7, 0x51a7),
            'different_mac_high_byte': ([whole], 7, 0x52a6),
            'different_local_sequence': (pieces, 8, 0x51a6),
            'different_input_frame_counter': ([tag[:1] + b'\x35' + whole[2:]], 7, 0x51a6),
        }
        results = {}
        for name, (parts, seq, mac_seq) in cases.items():
            events, prefixes = packetize(cp, parts, seq, mac_seq)
            require(events[:-1] == [None] * (len(parts)-1) and events[-1] is not None,
                    'unexpected frame boundary at publication')
            packet = events[-1]
            wire = send_arguments(ap, packet)
            packet_type, offset, size = struct.unpack_from('<3I', packet, 8)
            require((packet_type, offset, size) == (0, 128, len(whole)), 'unexpected bridge framing')
            require(wire == b''.join(parts), 'sender changed the synthetic frame')
            require(int.from_bytes(packet[40:44], 'little') == seq, 'wrong service sequence')
            results[name] = {'first_fixture_mac_sequence': mac_seq, 'local_prefix_first_two_bytes': prefixes,
                             'callback_lengths': list(map(len, parts)), 'bridge_valid_bytes': len(packet),
                             'send_bytes': len(wire), 'bridge_sha256': hashlib.sha256(packet).hexdigest(),
                             'send_sha256': hashlib.sha256(wire).hexdigest()}
        baseline = results['one_input']
        for name in ('split_after_first', 'split_after_second', 'three_inputs',
                     'different_mac_low_byte', 'different_mac_high_byte'):
            require(results[name]['bridge_sha256'] == baseline['bridge_sha256'],
                    f'{name} changed the bridge packet')
        require(results['different_local_sequence']['bridge_sha256'] != baseline['bridge_sha256'] and
                results['different_local_sequence']['send_sha256'] == baseline['send_sha256'], 'sequence control failed')
        require(results['different_input_frame_counter']['send_sha256'] != baseline['send_sha256'], 'prefix control failed')

        # The callback tests NAL type, not SPS syntax. This does not model what
        # a physical encoder emits when its radio peer powers on or reconnects.
        def gate_input(nal_header):
            unit = b'\0\0\0\1' + bytes([nal_header]) + b'inert'
            return tag + unit + struct.pack('<II', sum(unit), len(unit))

        headers = [0x65, 0x68, 0x67, 0x65]  # IDR, PPS, SPS, same IDR
        events, _ = packetize(cp, list(map(gate_input, headers)), 0, 0x5100, wait_for_sps=True)
        types = [struct.unpack_from('<I', packet, 8)[0] if packet else None for packet in events]
        require(types == [None, None, 1, 0], 'unexpected stream-start gate behavior')
        return {'scope': 'Synthetic clear data; CP callback with no second wrapper; Vista AP send arguments only',
                'cp_sha256': cp_identity['sha256'], 'ap_sha256': ap_identity['sha256'], 'cases': results,
                'startup_control': {'input_nal_headers': headers, 'output_packet_types': types,
                                    'link_or_encoder_restart_simulated': False},
                'observed_retail_v1_usb': False, 'radio_record_identity_established': False}
    finally:
        ap.close()


if __name__ == '__main__':
    print(json.dumps(verify_metadata(), indent=2))
