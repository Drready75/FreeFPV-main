"""Replay the G3 CP descriptor loan and publication in private Unicorn memory.

The fixture supplies ready IPC queues and assumes a completed SDU of the selected
class. It observes the hardware job request and supplies the post-job bytes as a
separate input. No peripheral, radio, media session, or USB peer is emulated.
The two-fragment control measures the stock CPU copy and stops the q4/5 job
builder before submission, without supplying any bytes to its destination.
"""
import argparse
import json
from pathlib import Path
import struct

from unicorn import (Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_MCLASS, UC_MODE_THUMB,
                     UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE)
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_R5,
                               UC_ARM_REG_R6, UC_ARM_REG_R7, UC_ARM_REG_SP)

from tools.verify_g3_cp_loaded import DEFAULT_DIR, ROOT, sha256, verify, verify_ipc_directions
from tools.verify_tbs_map import require
from v1lab.wlm_liveview import crc8_maxim


PROFILE = ROOT / 'work/g3-sparrow2-fw1600-za530_pro-20261210T183728Z/ipc.bin'
RECORD = ROOT / 'work/g3-upper8-k5565lmp/verified-payloads/channel-1-sequence-44774.bin'
REGS = (UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3)
CP_VIEW, PEER_VIEW = 0x30000000, 0x31000000  # fixture addresses only
NODE, FRAGMENT = CP_VIEW + 0x5000, CP_VIEW + 0x5080
BUFFER, OFFSET, SOURCE = CP_VIEW + 0x6000, 32, CP_VIEW + 0x7800
STACK, STOP = CP_VIEW + 0xf000, CP_VIEW + 0xff00


def private_cpu(cp):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
    cpu.mem_map(0, (len(cp) + 4095) & ~4095, UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(0, cp)
    cpu.mem_map(0x20000000, 0x70000, UC_PROT_READ | UC_PROT_WRITE)
    cpu.mem_map(CP_VIEW, 0x10000, UC_PROT_READ | UC_PROT_WRITE)
    return cpu


def run_until(cpu, start, stop):
    cpu.emu_start(start | 1, stop, count=20000)
    require(cpu.reg_read(UC_ARM_REG_PC) == stop, f'CP replay from {start:#x} did not reach {stop:#x}')


def replay(cp, profile, payload, sdu_class, *, available=True, destination_full=False):
    cpu = private_cpu(cp)

    def put(address, *words):
        cpu.mem_write(address, struct.pack(f'<{len(words)}I', *words))

    def word(address):
        return int.from_bytes(cpu.mem_read(address, 4), 'little')

    def call(address, *args):
        for reg, arg in zip(REGS, args, strict=True):
            cpu.reg_write(reg, arg)
        cpu.reg_write(UC_ARM_REG_SP, STACK)
        cpu.reg_write(UC_ARM_REG_LR, STOP | 1)
        run_until(cpu, address, STOP)
        return cpu.reg_read(UC_ARM_REG_R0)

    # The stock translator uses three 4-by-4 tables: view bases, lower and upper
    # bounds. The two fixture views do not alias in Unicorn; a missing translation fails.
    table = word(0x1b6b8)
    for index, base in ((1, PEER_VIEW), (4, CP_VIEW)):
        put(table + 4 * index, base)
    for index, base in ((0, PEER_VIEW), (5, CP_VIEW)):
        put(table + 0x40 + 4 * index, base)
        put(table + 0x80 + 4 * index, base + 0xffff)
    cpu.mem_write(word(0xd3c8) + 0x4e0, b'\x20')  # CP processor ID
    put(word(0xdcfc) + 0x1244, NODE + 0x200)  # synthetic radio instance, mode 0
    job_registers = NODE + 0x300
    put(word(0x27cd0), job_registers)  # private counter storage, no peripheral

    handle_for = {}
    control_for = {}
    ring_for = {}
    destination = {1: 4, 6: 5}[sdu_class]
    for index, queue in enumerate((0, 1, 4, 5)):
        src, dst, qid, kind, count, stride = struct.unpack_from('<4BII', profile, 0x58 + 20 * queue)
        require((qid, kind, count, stride) == (queue, 1, 128, 32), 'unexpected IPC profile row')
        handle = CP_VIEW + 0x100 + 0x80 * index
        control = handle + 0x30
        ring_offset = 0x1000 * (index + 1)
        handle_for[queue], control_for[queue], ring_for[queue] = handle, control, CP_VIEW + ring_offset
        put(handle, control)
        cpu.mem_write(control + 2, bytes((src, dst, qid, 0, kind)))
        put(control + 8, count, stride)
        enqueued = 127 + int(available) if queue == 0 else 128
        consumed = 127 if queue == 0 else 128
        if destination_full and queue == destination:
            consumed = 0
        put(control + 0x14, 0, 1, 1, enqueued, consumed, PEER_VIEW + ring_offset)

    descriptor = struct.pack('<8I', PEER_VIEW + BUFFER - CP_VIEW, OFFSET, 0x1000, 0,
                             0xa101, 0xa202, 0xa303, 0xa404)
    cpu.mem_write(ring_for[0] + 127 * 32, descriptor)
    put(NODE + 4, FRAGMENT, 37)
    put(NODE + 0x10, len(payload))
    put(FRAGMENT + 4, len(payload), 0, SOURCE, 0)
    cpu.mem_write(SOURCE, payload)
    cpu.mem_write(BUFFER, b'\xa5' * (OFFSET + len(payload) + 8))
    observed = []
    jobs = []

    def environment(uc, address, size, user_data):
        r0, r1, r2, _ = (uc.reg_read(reg) for reg in REGS)
        if address == 0x2cdb4:  # ready IPC handles, in place of RTOS open
            put(r0, handle_for[r1])
        elif address == 0x1ed9c:
            require((word(r2), word(r2 + 4), word(r2 + 0x20)) == (FRAGMENT, BUFFER + OFFSET, len(payload)),
                    'unexpected source chain, destination, or byte count at job submission')
            require(bytes(uc.mem_read(word(FRAGMENT + 0xc), word(FRAGMENT + 4))) == payload,
                    'wrong fragment at job submission')
            return  # execute the stock job builder
        elif address == 0x1ee8c:
            job = uc.reg_read(UC_ARM_REG_R4)
            require((word(job + 8) & 0x3fff, word(job + 0x10), word(job + 0x14)) ==
                    (len(payload), FRAGMENT, BUFFER + OFFSET), 'job fields differ from the IPC request')
            jobs.append(sha256(bytes(uc.mem_read(job, 64))))
            return  # execute the stock counter update against fixture storage
        elif address == 0x1e94:
            # This is the experiment boundary. Do not infer a copy or any
            # hardware transform: the following stage gets known bytes as input.
            require(len(jobs) == 1 and word(job_registers + 0x24) == 1, 'no job before completion wait')
            uc.mem_write(BUFFER + OFFSET, payload)
            observed.append('job')
        elif address == 0x7de6:
            observed.append('unknown_header')
            return
        elif address == 0x7e18:
            observed.append('6d_header')
            return
        # Other replacements are clock, log and RTOS delay services only.
        uc.reg_write(UC_ARM_REG_R0, 0)
        uc.reg_write(UC_ARM_REG_R1, 0)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    for address in (0x2cdb4, 0x1ed9c, 0x1ee8c, 0x1e94, 0x7de6, 0x7e18, 0xd540, 0x330a, 0x3358, 0xcd0):
        cpu.hook_add(UC_HOOK_CODE, environment, begin=address, end=address)
    call(0x7758, 0, 0, 0, 0)
    service_table = word(0x7754) + 10
    for service, queue in struct.iter_unpack('<BB', cp[service_table:service_table + 4]):
        call(0x6f88, service, queue, 0, 0)
    rc = call(0x23204, 0, 0, sdu_class, NODE)
    other = 5 if destination == 4 else 4
    read = word(control_for[0] + 0x24)
    count = word(control_for[destination] + 0x20) - 128
    require(word(control_for[other] + 0x20) == 128, 'other service published a descriptor')
    submitted = available and not destination_full
    require((rc, read, count) == ((1, 128, 1) if submitted else (0, 127, 0)), 'unexpected queue counts')
    header_path = '6d_header' if payload[0] == 0x6d else 'unknown_header'
    require(observed == (['job', header_path] if submitted else []), 'unexpected job or header path')
    expected = bytearray(descriptor)
    struct.pack_into('<I', expected, 12, len(payload))
    slot = bytes(cpu.mem_read(ring_for[destination], 32))
    require(slot == (expected if submitted else bytes(32)), 'wrong published descriptor')
    contents = bytes(cpu.mem_read(BUFFER, OFFSET + len(payload) + 8))
    middle = payload if submitted else b'\xa5' * len(payload)
    require(contents == b'\xa5' * OFFSET + middle + b'\xa5' * 8, 'unexpected byte change in this fixture')
    return {'assumed_sdu_class': sdu_class, 'loan_available': available, 'loan_queue': 0,
            'loan_entries_consumed': read - 127, 'destination_queue': destination,
            'destination_full': destination_full, 'entries_published': count,
            'header_path': header_path if submitted else None, 'ipc_valid_bytes': word(ring_for[destination] + 12),
            'job_sha256': jobs[0] if jobs else None, 'post_job_input_sha256': sha256(payload) if submitted else None}


def two_fragment_control(cp):
    cpu = private_cpu(cp)
    # Both list nodes live in fixture CP-local RAM. The data buffers are disjoint
    # and in descending address order, so a linear read cannot produce the answer.
    first, second = 0x20050000, 0x20050100
    first_source, second_source = SOURCE + 0x100, SOURCE
    fragments = ((first, first_source, b'ABC', second), (second, second_source, b'0123456789abcdef', 0))
    expected = b'ABC0123456789abcdef'
    for fragment, source, data, next_fragment in fragments:
        cpu.mem_write(fragment, struct.pack('<5I', 0, len(data), 0, source, next_fragment))
        cpu.mem_write(source, data)
    cpu.mem_write(NODE + 4, struct.pack('<4I', first, 0, 0, len(expected)))

    # Enter just after the successful allocation at 0x19370. The stock loop
    # starts its accumulated offset at zero and writes descriptor +4 = 0 on exit.
    descriptor = STACK + 4
    cpu_buffer = BUFFER + 0x400
    guard = b'\xa5' * 8
    cpu.mem_write(descriptor, struct.pack('<2I', cpu_buffer, 0xffffffff))
    cpu.mem_write(cpu_buffer - len(guard), guard + b'\xa5' * len(expected) + guard)
    cpu.reg_write(UC_ARM_REG_SP, STACK)
    cpu.reg_write(UC_ARM_REG_R5, descriptor)
    cpu.reg_write(UC_ARM_REG_R6, 0)
    cpu.reg_write(UC_ARM_REG_R7, NODE)
    run_until(cpu, 0x1937a, 0x19398)  # includes the original memcpy call at 0x19386
    contents = bytes(cpu.mem_read(cpu_buffer - len(guard), len(expected) + 2 * len(guard)))
    measured = contents[len(guard):-len(guard)]
    require(contents == guard + expected + guard, 'CPU fragment order, output or guards differ')
    require(cpu.reg_read(UC_ARM_REG_R6) == len(expected) and cpu.mem_read(descriptor + 4, 4) == bytes(4),
            'unexpected CPU copy count or descriptor offset')

    # Same input list, separate loan. Execute the shared q4/5 helper, including
    # link preparation at 0x1e754 and the builder at 0x1ed9c. No completion stage.
    loan = NODE + 0x100
    cpu.mem_write(loan, struct.pack('<4I', BUFFER, OFFSET, 0x1000, 0))
    untouched = b'\xa5' * (OFFSET + len(expected) + len(guard))
    cpu.mem_write(BUFFER, untouched)
    register_table, = struct.unpack_from('<I', cp, 0x27cd0)
    cpu.mem_write(register_table, struct.pack('<I', NODE + 0x300))  # private read counter, slot zero
    cpu.reg_write(UC_ARM_REG_R0, 0)
    cpu.reg_write(UC_ARM_REG_R1, loan)
    cpu.reg_write(UC_ARM_REG_R2, NODE)
    run_until(cpu, 0x22798, 0x1ee8c)
    job = cpu.reg_read(UC_ARM_REG_R4)
    length_word, _, chain, destination = struct.unpack('<4I', cpu.mem_read(job + 8, 16))
    length = length_word & 0x3fff
    hw_alias = 0x50200000  # address delta loaded at 0x1e75a for CP-local links
    require((chain, destination, length) == (first + hw_alias, BUFFER + OFFSET, len(expected)),
            'unexpected two-fragment job head, destination or length')
    require(struct.unpack('<I', cpu.mem_read(loan + 12, 4)) == (length,), 'loan and job lengths differ')
    first_link = struct.unpack('<3I', cpu.mem_read(first, 12))
    last_link = struct.unpack('<3I', cpu.mem_read(second, 12))
    require(first_link == (first_source, 3, second + hw_alias), 'wrong first hardware fragment link')
    require(last_link == (second_source, 16, 0xfffffffc), 'wrong final hardware fragment link')
    require(cpu.mem_read(BUFFER, len(untouched)) == untouched, 'loan contents changed before submission')
    return {
        'fragment_lengths': [first_link[1], last_link[1]],
        'cpu_copy': {'call_site': '0x19386', 'descriptor_offset': 0, 'measured_output_hex': measured.hex(),
                     'guards_intact': True},
        'job_before_submission': {'builder': '0x1ed9c', 'stop_pc': '0x1ee8c', 'chain_head': hex(chain),
                                  'first_next': hex(first_link[2]), 'terminator': hex(last_link[2]),
                                  'destination_offset': destination - BUFFER, 'length_14bit': length,
                                  'loan_untouched': True},
        'hardware_output': {'predicted_if_gather_hex': measured.hex(), 'measured_output_hex': None},
    }


def queue_storage_control(cp, profile):
    """Run CP initialization and open without a peer, then supply two peer queue controls."""
    cpu = private_cpu(cp)

    def word(address):
        return int.from_bytes(cpu.mem_read(address, 4), 'little')

    table = word(0x1b7dc)
    registry = word(0x1b7d8)
    cpu.mem_map(table, 4096, UC_PROT_READ | UC_PROT_WRITE)
    cpu.mem_write(table, profile[0x50:])
    mailbox_table = word(0xe174)
    cpu.mem_write(mailbox_table + 1, bytes((6, 2)))  # synthetic mailbox, no peripheral
    allocations = []
    next_free = CP_VIEW + 0x1000

    def allocate(uc, address, size, unused):
        nonlocal next_free
        length = uc.reg_read(UC_ARM_REG_R1)
        require(length > 0 and next_free + length < NODE, 'unexpected queue allocation')
        allocations.append((address, length, next_free))
        uc.reg_write(UC_ARM_REG_R0, next_free)
        next_free += (length + 7) & ~7
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def enter(address, argument):
        cpu.reg_write(UC_ARM_REG_SP, STACK)
        cpu.reg_write(UC_ARM_REG_LR, STOP | 1)
        cpu.reg_write(UC_ARM_REG_R0, argument)
        run_until(cpu, address, STOP)
        return cpu.reg_read(UC_ARM_REG_R0)

    for allocator in (0x10e2, 0x10bc):
        cpu.hook_add(UC_HOOK_CODE, allocate, begin=allocator, end=allocator)
    enter(0x1b6bc, 0)
    control = word(registry)
    require((0x10e2, 44, control) in allocations and word(table + 0x18) == control,
            'queue 0 control not published by CP')
    require(all(word(registry + q*32) == 0 and enter(0x1d2c8, q) == 0 for q in (4, 5)),
            'outgoing queue unexpectedly opened without a peer control')
    allocations.clear()
    require(enter(0x1d2c8, 0) == registry, 'queue 0 open failed')
    require(allocations == [(0x10bc, 128 * 32, word(control + 0x28))], 'unexpected loan ring storage')
    require((word(control + 0x20), word(control + 0x24)) == (0, 0), 'unexpected initial counters')
    # Supply only control metadata. No payload pointers or frame bytes are supplied.
    allocations.clear()
    for q in (4, 5):
        peer_control = NODE + 64 * q
        cpu.mem_write(peer_control + 2, bytes((32, 0, q, 0, 1)))
        cpu.mem_write(peer_control + 8, struct.pack('<2I', 128, 32))
        cpu.mem_write(peer_control + 0x10, bytes((6, 0, 2, 1)))
        cpu.mem_write(table + 0x18 + 20*q, struct.pack('<I', peer_control))
        handle = registry + 32*q
        require(enter(0x1d2c8, q) == handle and word(handle) == peer_control and
                word(peer_control + 0x18) == 1, 'CP did not attach the supplied peer control')
    require(not allocations, 'peer attach allocated queue backing in CP')
    return {'scope': 'CP instructions; private allocator and peer control fixtures',
            'queue_0_cp_control_bytes': 44, 'queue_0_cp_ring_bytes': 4096,
            'queue_4_5_without_peer': 'open returned null', 'queue_4_5_with_peer': 'attach without CP ring allocation',
            'referenced_payload_allocator_identified': False, 'ap_consumer_identified': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cp-directory', type=Path, default=DEFAULT_DIR)
    parser.add_argument('--ipc', type=Path, default=PROFILE)
    parser.add_argument('--record', type=Path, default=RECORD)
    args = parser.parse_args()
    verify(args.cp_directory)
    verify_ipc_directions(args.ipc)
    cp = (args.cp_directory / 'cp_BLLK.bin').read_bytes()
    profile, record = args.ipc.read_bytes(), args.record.read_bytes()
    require(sha256(record) == 'a8d3db328dfae383f2d547b3c55794f3d978cbc44746ad0d7dc414c61ca6909a',
            'unexpected RF record')
    control = bytearray(len(record))
    control[0] = 0x6d
    struct.pack_into('<I', control, 6, len(control))
    control[15] = crc8_maxim(control[:15])
    cases = [replay(cp, profile, data, cls) for data in (record, bytes(control)) for cls in (1, 6)]
    require(len({case['job_sha256'] for case in cases}) == 1, 'equal-length fixtures produced different jobs')
    cases.append(replay(cp, profile, record, 1, available=False))
    cases.append(replay(cp, profile, record, 1, destination_full=True))
    print(json.dumps({'scope': __doc__.strip(), 'cp_sha256': sha256(cp), 'ipc_sha256': sha256(profile),
                      'cases': cases, 'two_fragment_control': two_fragment_control(cp),
                      'queue_storage_control': queue_storage_control(cp, profile)}, indent=2))


if __name__ == '__main__':
    main()
