import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys

import pytest

from lab.scripts.inspect_vista_media import channel_records
from lab.scripts.verify_pigeon_frame import verify_clear_frame
from lab.tests.test_pigeon_media_records import fragment


# Inert record bodies, at the input of the normal V1 clear record parser.
# 3 start codes + NAL headers, then 251*129 + 5*131 + 19*165: 290 bytes, sum 36463.
PREFIX = bytes.fromhex('00 00 00 01 61')
HEADER = bytes.fromhex('47 34 12 00 08 00 00 01')
TAIL = bytes.fromhex('6f 8e 00 00 22 01 00 00')
BODIES = (HEADER + PREFIX + b'\x81'*251, PREFIX + b'\x83'*5, PREFIX + b'\xa5'*19 + TAIL)


def test_stock_v1_writes_and_accepts_inert_frame():
    pytest.importorskip('unicorn')
    pytest.importorskip('Crypto')
    from lab.scripts.verify_pigeon_media_setup import BUFFER, DECODER, SCRATCH, arm_cpu, call
    from tools.verify_tbs_map import CP_SHA256, DEFAULT_CP
    from unicorn import UC_HOOK_CODE
    from unicorn.arm_const import UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC, UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0

    if not DEFAULT_CP.exists():
        pytest.skip('requires stock V1 CP image')
    image = DEFAULT_CP.read_bytes()
    assert hashlib.sha256(image).hexdigest() == CP_SHA256
    cpu = arm_cpu(image)
    cpu.reg_write(UC_ARM_REG_C1_C0_2, cpu.reg_read(UC_ARM_REG_C1_C0_2) | (0xf << 20))
    cpu.reg_write(UC_ARM_REG_FPEXC, 1 << 30)  # NEON unsigned byte sum
    context = SCRATCH + 0x300
    cpu.mem_write(context + 4, struct.pack('<I', DECODER))
    cpu.mem_write(context + 0x6c, b'\x01')  # G tag
    cpu.mem_write(DECODER + 0x18c, struct.pack('<I', 0x1234))
    cpu.mem_write(DECODER + 0x1e0, struct.pack('<I', 2))
    call(cpu, 0x101371b4, BUFFER, context)
    assert bytes(cpu.mem_read(BUFFER, 8)) == HEADER
    for contribution in (BODIES[0][8:], BODIES[1], BODIES[2][:-8]):
        cpu.mem_write(BUFFER, contribution)
        call(cpu, 0x10152994, BUFFER, len(contribution), DECODER + 0x1d8)
    call(cpu, 0x1013717c, BUFFER, context, 290)
    assert bytes(cpu.mem_read(BUFFER, 8)) == TAIL

    # Feed only complete inert records to the stock normal parser and its frame
    # accounting routine. Stub logging; observe the unmodified comparison result.
    def skip_log(uc, *args):
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    comparisons = []
    cpu.hook_add(UC_HOOK_CODE, skip_log, begin=0x100227a8, end=0x100227a8)
    cpu.hook_add(UC_HOOK_CODE, lambda uc, *args: comparisons.append(uc.reg_read(UC_ARM_REG_R0)),
                 begin=0x10133ec8, end=0x10133ec8)
    fields = SCRATCH + 0x200
    cpu.mem_write(DECODER + 0xa64, struct.pack('<I', BUFFER))
    for sequence, body in zip((65535, 0, 1), BODIES, strict=True):
        # 0x10029e38 sets the local marker and low sequence byte; 0x1002d4f0
        # excludes the eight local bytes from the published record length.
        cpu.mem_write(BUFFER, bytes((0xff, sequence & 255)) + bytes(6) + body)
        cpu.mem_write(DECODER + 0xa6c, struct.pack('<I', len(body)))
        call(cpu, 0x10135624, context, fields, fields + 4, fields + 8)
        assert cpu.reg_read(UC_ARM_REG_R0) == 0
        call(cpu, 0x10133ba4, context, *struct.unpack('<III', cpu.mem_read(fields, 12)))
    assert struct.unpack('<II', cpu.mem_read(DECODER + 0x194, 8)) == (290, 36463)
    assert comparisons == [1]


def clear_snapshot(directory, bodies=BODIES, *, omit=(), first=65535):
    # Use the existing normal MAC fragment fixture. All transport and block
    # reports here are unit-test inputs, not measurements from the receiver.
    parts = []
    for index, body in enumerate(bodies):
        sequence = (first + index) & 0xffff
        for part, piece in enumerate((body[:5], body[5:])):
            if (index, part) not in omit:
                parts.append(fragment(100*index + part, sequence, part, part == 1, piece))
    rows = [r for part in parts for r in part]
    blocks = {(p[0]['sample'], 1, 16): dict(complete=True, blocks=4, crc24b_mask=15) for p in parts}
    records = []
    for record, body in channel_records(rows, blocks, source_order=True):
        records.append(record)
        if body is not None:
            (directory / (record['layout']['sha256'] + '.bin')).write_bytes(body)
    fixture_bytes = b''.join(bytes.fromhex(p[0]['payload_hex']) for p in parts)
    return dict(path='inert clear MAC fixture', sha256=hashlib.sha256(fixture_bytes).hexdigest(), records=records)


def test_complete_frame_cli_and_single_snapshot_boundary(tmp_path):
    snapshot = clear_snapshot(tmp_path)
    report = tmp_path / 'snapshot.json'
    report.write_text(json.dumps(snapshot))
    cmd = [sys.executable, '-m', 'lab.scripts.verify_pigeon_frame', '--clear-snapshot', str(report),
           '--sequences', '65535', '1', str(tmp_path)]
    result = json.loads(subprocess.check_output(cmd))
    assert result == dict(source=snapshot['path'], source_sha256=snapshot['sha256'], tag='G', frame_counter24=0x1234,
                          first_sequence=65535, last_sequence=1, records=3, verified_frame_bytes=290,
                          verified_byte_sum=36463)
    report.write_text(json.dumps(snapshot) + '\n' + json.dumps(snapshot))
    run = subprocess.run(cmd, capture_output=True)
    assert run.returncode != 0 and not run.stdout


def test_missing_fragment_and_whole_record(tmp_path):
    for omitted, reason in [([(1, 0)], 'missing fragment'), ([(1, 0), (1, 1)], 'nonconsecutive')]:
        with pytest.raises(ValueError, match=reason):
            verify_clear_frame(clear_snapshot(tmp_path, omit=omitted), tmp_path)


@pytest.mark.parametrize(('index', 'body', 'reason'), [
    (0, BODIES[0][8:], 'initial tag'),
    (0, BODIES[0][:-1] + b'\0', 'premature'),
    (1, HEADER + BODIES[1], 'additional frame start'),
    (1, bytes.fromhex('0000010100') + bytes(19), 'clear prefix'),
    (1, BODIES[1] + b'x'*16, 'unambiguous clear prefix'),  # sequence zero / counter 0x010000
    (1, BODIES[1].replace(b'\x61', b'\x21'), 'normal clear media prefix'),
    (2, BODIES[2][:-1] + b'\x01', 'trailer'),
    (2, BODIES[2][:-8] + bytes(4) + TAIL[4:], 'differs from trailer'),
    (2, BODIES[2][:-4] + bytes(4), 'differs from trailer'),
])
def test_refuse_ambiguous_boundaries_and_check_both_fields(tmp_path, index, body, reason):
    bodies = list(BODIES)
    bodies[index] = body
    with pytest.raises(ValueError, match=reason):
        verify_clear_frame(clear_snapshot(tmp_path, bodies), tmp_path)


def test_refuse_reordering_and_substitution(tmp_path):
    snapshot = clear_snapshot(tmp_path)
    first, middle, _ = snapshot['records']
    middle['sources'][0]['sample'] = 1  # simultaneous; no earlier header in the TB
    with pytest.raises(ValueError, match='ambiguous record order'):
        verify_clear_frame(snapshot, tmp_path)
    first['sources'][1]['sample'] = 5  # required piece arrives after the next record
    with pytest.raises(ValueError, match='overlapping records'):
        verify_clear_frame(snapshot, tmp_path)
    snapshot = clear_snapshot(tmp_path)
    path = tmp_path / (snapshot['records'][1]['layout']['sha256'] + '.bin')
    path.write_bytes(path.read_bytes()[::-1])  # same length and sum, wrong record
    with pytest.raises(ValueError, match='differs from snapshot'):
        verify_clear_frame(snapshot, tmp_path)


def test_protected_44774_alone(tmp_path):
    folder = Path('work/g3-upper8-k5565lmp')
    capture = folder / 'verified-payloads/channel-1-sequence-44774.bin'
    report = folder / 'accepted-rv-media.jsonl'
    if not capture.exists() or not report.exists():
        pytest.skip('requires saved RF record 44774 and its snapshot report')
    digest = 'a8d3db328dfae383f2d547b3c55794f3d978cbc44746ad0d7dc414c61ca6909a'
    assert hashlib.sha256(capture.read_bytes()).hexdigest() == digest
    shutil.copyfile(capture, tmp_path / (digest + '.bin'))
    snapshot, = [s for s in map(json.loads, report.read_text().splitlines()) if s['path'] == str(folder / '02.iq')]
    with pytest.raises(ValueError, match='no unambiguous clear prefix at 44774'):
        verify_clear_frame(snapshot, tmp_path, (44774, 44774))
