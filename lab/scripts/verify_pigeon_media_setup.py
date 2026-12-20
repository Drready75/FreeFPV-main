"""Exercise the stock media setup with public test inputs. Requires Unicorn and PyCryptodome.

The ARM instructions build the descriptors. The queue observer only records them;
it does not implement a CryptoCell engine. No device or RF input is required.
"""
import argparse
import json
import struct
from pathlib import Path

from Crypto.Cipher import AES
from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_CODE, UC_MODE_ARM, UC_PROT_EXEC, UC_PROT_READ, UC_PROT_WRITE
from unicorn.arm_const import (UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_R2, UC_ARM_REG_R3, UC_ARM_REG_R4, UC_ARM_REG_SP)

from tools.verify_pigeon_phy_control import compare_media_routes
from tools.verify_tbs_map import CP_BASE, CP_SHA256, DEFAULT_CP, RawArmImage, require, sha256


# NIST SP 800-38A, F.5.5. These bytes belong only to the public test vector.
TEST_KEY = bytes.fromhex('603deb1015ca71be2b73aef0857d77811f352c073b6108d72d9810a30914dff4')
TEST_STATE = bytes(range(0xf0, 0x100))
PLAIN = bytes.fromhex('6bc1bee22e409f96e93d7e117393172aae2d8a571e03ac9c9eb76fac45af8e51')
NIST_CIPHER = bytes.fromhex('601ec313775789a5b7a7f504bbf3d228f443e3ca4d62b59aca84e990cacaf5c5')

# Private address space of the emulator, separate from the firmware image.
SCRATCH = 0x200000
STOP = SCRATCH + 0xff00
STACK = SCRATCH + 0xf000
KEY = SCRATCH + 0x100
STATE = SCRATCH + 0x200
BUFFER = SCRATCH + 0x1000
DECODER = SCRATCH + 0x4000


def call(cpu, entry, *args):
    for reg, arg in zip((UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3), args):
        cpu.reg_write(reg, arg)
    if len(args) > 4:
        cpu.mem_write(STACK, struct.pack('<' + 'I'*(len(args)-4), *args[4:]))
    cpu.reg_write(UC_ARM_REG_SP, STACK)
    cpu.reg_write(UC_ARM_REG_LR, STOP)
    cpu.emu_start(entry, STOP, count=100_000)
    require(cpu.reg_read(UC_ARM_REG_PC) == STOP, 'ARM test did not return')


def software_vector(cpu):
    schedule = SCRATCH + 0x500
    partial, position = SCRATCH + 0x300, SCRATCH + 0x400
    cpu.mem_write(STATE, TEST_STATE)
    cpu.mem_write(BUFFER, PLAIN)
    call(cpu, 0x1009c3c0, KEY, 256, schedule)
    require(cpu.reg_read(UC_ARM_REG_R0) == 0, 'software key schedule failed the public vector')
    call(cpu, 0x1009e598, BUFFER, BUFFER, len(PLAIN), schedule, STATE, partial, position)
    actual = bytes(cpu.mem_read(BUFFER, len(PLAIN)))
    require(actual[:16] == NIST_CIPHER[:16], 'first software AES block failed the NIST vector')

    # The distinct software routine increments the first eight bytes as a BE integer.
    next_state = (int.from_bytes(TEST_STATE[:8], 'big')+1).to_bytes(8, 'big') + TEST_STATE[8:]
    stream = AES.new(TEST_KEY, AES.MODE_ECB).encrypt(next_state)
    expected_second = bytes(a ^ b for a, b in zip(PLAIN[16:], stream))
    require(actual[16:] == expected_second and actual[16:] != NIST_CIPHER[16:],
            'second block does not distinguish the two counter layouts')
    return {'nist_first_block_matches': True, 'nist_second_block_matches': False,
            'software_second_block_matches_first_eight_byte_increment': True}


def media_descriptors(cpu):
    descriptors = []

    def enqueue(uc, address, size, user_data):
        words = struct.unpack('<6I', uc.mem_read(uc.reg_read(UC_ARM_REG_R1), 24))
        descriptors.append(words)
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    def complete(uc, address, size, user_data):
        uc.reg_write(UC_ARM_REG_PC, uc.reg_read(UC_ARM_REG_LR))

    # Nothing submits to MMIO; there is no hardware peripheral mapped in this test.
    cpu.hook_add(UC_HOOK_CODE, enqueue, begin=0x100cfae0, end=0x100cfae0)
    cpu.hook_add(UC_HOOK_CODE, complete, begin=0x100cfb50, end=0x100cfb50)
    cpu.mem_write(DECODER+0x134+8, struct.pack('<II', KEY, STATE))
    cases = []
    # The long case uses the public length and counter of record 44774, not its payload.
    for tag, length, counter in [(b'', 19, TEST_STATE[9:12]), (b'', 20, TEST_STATE[9:12]),
                                 (b'G'+bytes(7), 29, TEST_STATE[9:12]), (b'', 20, b'\0\0\1'),
                                 (b'', 2530, bytes.fromhex('e6ae05'))]:
        header_size = len(tag)+4
        aligned = (length-header_size)//16*16
        initial_state = TEST_STATE[:9]+bytes(3)+TEST_STATE[12:]
        cpu.mem_write(STATE, initial_state)
        body = tag+b'\0'+counter+bytes([0xa5])*(length-header_size)
        cpu.mem_write(BUFFER, b'abcdefgh'+body+b'guard')
        descriptors.clear()
        call(cpu, 0x1013352c, DECODER, BUFFER, length)
        after = bytes(cpu.mem_read(BUFFER, 8+length+5))
        expected = tag+b'\0\0\0\1'+body[header_size:] if aligned else body
        require(after == b'abcdefgh'+expected+b'guard', 'unexpected prefix, span, or guard bytes')
        loaded_state = TEST_STATE[:9]+counter+TEST_STATE[12:] if aligned else initial_state
        require(bytes(cpu.mem_read(STATE, 16)) == loaded_state,
                'record contribution to the counter state changed')
        if aligned:
            require(len(descriptors) == 3, 'wrong number of hardware descriptors')
            iv, key, data = descriptors
            # Linux ccree descriptor fields: setup operation, key size, cipher mode and flow.
            require(iv[0] == STATE and iv[1] == (16 << 2 | 2) and iv[4] == 0x02000820,
                    'state is not a 16-byte LOAD_STATE1 in CTR mode')
            require(key[0] == KEY and key[1] == (32 << 2 | 2) and key[4] == 0x04800820,
                    'key is not a 32-byte LOAD_KEY0 in AES-256 CTR mode')
            require(data[0] == data[2] == BUFFER+8+header_size and data[4] == 1 and
                    data[1] == data[3] == (aligned << 2 | 2), 'incorrect in-place AES span')
        else:
            require(not descriptors, 'sub-block record submitted to hardware')
        cases.append({'record_bytes': length, 'counter24': int.from_bytes(counter, 'little'),
                      'tag_bytes': len(tag), 'descriptor_count': len(descriptors),
                      'processed_bytes': aligned, 'suffix_bytes': length-header_size-aligned})
    return cases


def arm_cpu(image):
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(CP_BASE, (len(image)+4095) & ~4095, UC_PROT_READ | UC_PROT_EXEC)
    cpu.mem_write(CP_BASE, image)
    cpu.mem_map(SCRATCH, 0x10000, UC_PROT_READ | UC_PROT_WRITE)
    return cpu


def dispatch_gate(image, *, goggles2):
    """Run the config-copy body and the three-instruction dispatch test on dummy structs.

    The helper's two inputs are synthetic pointers. No runtime configuration, provisioned
    state, hardware descriptor submission, or modified firmware branch enters this test.
    """
    cpu = arm_cpu(image)
    if goggles2:
        local, start, end = 0x164, 0x100bf858, 0x100bf8b4
        dispatch, disabled = 0x100b7c94, 0x100b7cc4
    else:
        local, start, end = 0x134, 0x10139c9c, 0x10139cf4
        dispatch, disabled = 0x101368dc, 0x101368fc
    config = SCRATCH+0x800
    cases = []
    for flag in (0, 1, 0xa5):
        cpu.mem_write(DECODER, bytes(0x300))
        cpu.mem_write(config+0x99, bytes([flag]))
        cpu.reg_write(UC_ARM_REG_R1, DECODER+local)
        cpu.reg_write(UC_ARM_REG_R3, config)
        cpu.emu_start(start, end, count=64)
        require(cpu.reg_read(UC_ARM_REG_PC) == end, 'configuration body did not finish')
        enable, = struct.unpack('<I', cpu.mem_read(DECODER+local+0x20, 4))
        cpu.reg_write(UC_ARM_REG_R4, DECODER)
        cpu.emu_start(dispatch, STOP, count=3)
        dest = cpu.reg_read(UC_ARM_REG_PC)
        expected = bool(flag) and not goggles2
        require(enable == int(expected), 'unexpected codec-local enable value')
        require(dest == (dispatch+12 if expected else disabled), 'unexpected stock dispatch destination')
        cases.append({'input_flag': flag, 'stored_enable': enable, 'selected_codec_transform': expected})
    return cases


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cp', type=Path, default=DEFAULT_CP)
    parser.add_argument('--goggles2-cp', type=Path, help='also compare the stock V1 and Goggles 2 codec dispatch gates')
    args = parser.parse_args()
    v1 = RawArmImage(args.cp)
    require(sha256(v1.data) == CP_SHA256, 'unexpected CP image')
    cpu = arm_cpu(v1.data)
    cpu.mem_write(KEY, TEST_KEY)
    report = {'cp_sha256': CP_SHA256, 'software_vector': software_vector(cpu),
              'media_descriptor_cases': media_descriptors(cpu), 'hardware_cipher_executed': False}
    if args.goggles2_cp:
        g2 = RawArmImage(args.goggles2_cp)
        report['reference_comparison'] = compare_media_routes(v1, g2)
        report['v1_codec_dispatch'] = dispatch_gate(v1.data, goggles2=False)
        report['goggles2_codec_dispatch'] = dispatch_gate(g2.data, goggles2=True)
    print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
