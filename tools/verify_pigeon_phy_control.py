#!/usr/bin/env python3
"""Verify offline Pigeon PHY-control anchors in the V1 CP RTOS image.

The verifier covers the Gold generator and its hop consumer, the scheduling
records, MAC framing, and the stock receiver's media transform setup.
It reads only the ignored local cp_RTOS image and never contacts a device.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from tools.verify_tbs_map import (
    CP_SHA256,
    DEFAULT_CP,
    RawArmImage,
    decompress_scatter,
    expect_words,
    ram_read,
    require,
    sha256,
)

GOLD_FUNCTION = 0x100382B4
GOLD_FUNCTION_SIZE = 0xC4
GOLD_FUNCTION_SHA256 = "92b926ed6dab225d9d943cd0171ecc9b649aad0345900fa9990244bd64a2ec85"
GOLD_CONSUMER = 0x10038408
GOLD_CONSUMER_SIZE = 0x88
GOLD_CONSUMER_SHA256 = "3ca6aa36727d0b51a1397c6d6006e54bd3ed3dd9d92422fcac751c84f3511d6e"
GOLD_SEED_SETTER = 0x10036E88
GOLD_SEED_CALLERS = (
    0x10039EE4,
    0x100614C8,
    0x10061514,
    0x10061680,
    0x10061C0C,
    0x10061C84,
    0x10063450,
)
RESOURCE_ENVELOPE = 0x10050C80
DL_TB_PARSER = 0x10088280
DL_TB_PARSER_PREFIX_SHA256 = "f8c0dc6a77af1a5e590669663c2a240085965beb508e3d761a7f6ae15e6afc5d"


def _step_gold(register: int, taps: tuple[int, ...]) -> int:
    feedback = 0
    for tap in taps:
        feedback ^= (register >> tap) & 1
    return ((register >> 1) | (feedback << 30)) & 0x7FFFFFFF


def gold_sequence(c_init: int, count: int, nc: int = 1600) -> tuple[int, ...]:
    """Emulate the bit-exact 31-bit generator at CP VA 0x100382b4."""
    if not 0 <= c_init < (1 << 31):
        raise ValueError("c_init must fit 31 bits")
    if count < 0:
        raise ValueError("count must be non-negative")
    if nc < 31:
        raise ValueError("nc must be at least 31")

    x1 = 1
    x2 = c_init
    for _ in range(31, nc):
        x1 = _step_gold(x1, (0, 3))
        x2 = _step_gold(x2, (0, 1, 2, 3))

    output = []
    for _ in range(count):
        x1 = _step_gold(x1, (0, 3))
        x2 = _step_gold(x2, (0, 1, 2, 3))
        output.append(((x1 >> 30) ^ (x2 >> 30)) & 1)
    return tuple(output)


def verify_gold_hopping(image: RawArmImage) -> dict[str, Any]:
    require(
        sha256(image.read(GOLD_FUNCTION, GOLD_FUNCTION_SIZE)) == GOLD_FUNCTION_SHA256,
        "Gold generator changed",
    )
    expect_words(
        image,
        0x100382C4,
        (0xE3A01001, 0xE1A00003, 0xE3A0201F),
        "Gold register initialization",
    )
    expect_words(
        image,
        0x100382D4,
        (0xE2016001, 0xE7E071D1, 0xE0266007, 0xE1A06F06, 0xE18610A1),
        "Gold x1 recurrence",
    )
    expect_words(
        image,
        0x100382E8,
        (
            0xE2006001,
            0xE7E070D0,
            0xE0266007,
            0xE7E07150,
            0xE0266007,
            0xE7E071D0,
            0xE0266007,
            0xE1A06F06,
            0xE18600A0,
        ),
        "Gold x2 recurrence",
    )
    require(image.u32(0x10038310) == 0xE3520D19, "Gold Nc=1600 comparison changed")
    expect_words(
        image,
        0x10038358,
        (0xE1A06F21, 0xE0266F20, 0xE0857082, 0xE1C760B0),
        "Gold output-bit store",
    )
    require(image.direct_branch_refs(GOLD_FUNCTION) == [0x10038420], "Gold generator caller changed")

    require(
        sha256(image.read(GOLD_CONSUMER, GOLD_CONSUMER_SIZE)) == GOLD_CONSUMER_SHA256,
        "Gold frequency-hop consumer changed",
    )
    expect_words(
        image,
        0x10038414,
        (0xE3A02028, 0xE5940070, 0xE28410A8),
        "40-bit Gold request",
    )
    require(image.branch_target(0x10038420) == GOLD_FUNCTION, "Gold consumer call target changed")
    require(
        image.direct_branch_refs(GOLD_CONSUMER) == [0x100385CC, 0x10050D90],
        "Gold consumer callers changed",
    )

    expect_words(
        image,
        GOLD_SEED_SETTER,
        (0xE59F2A9C, 0xE7922000, 0xE582100C, 0xE5801070, 0xE12FFF1E),
        "Gold seed setter",
    )
    require(image.direct_branch_refs(GOLD_SEED_SETTER) == list(GOLD_SEED_CALLERS), "Gold seed callers changed")

    return {
        "function": GOLD_FUNCTION,
        "input": "31-bit c_init",
        "nc": 1600,
        "output": "one u16 containing bit 0 or 1 per generated bit",
        "consumer": GOLD_CONSUMER,
        "consumer_bit_count": 40,
        "seed_context_offset": 0x70,
        "selection": {
            "bit_0": {"frequency_u16_offset": 0x9C, "bandwidth_u8_offset": 0xA0},
            "bit_1": {"frequency_u16_offset": 0x9E, "bandwidth_u8_offset": 0xA2},
            "frequency_schedule_u16_offset": 0xA8,
            "bandwidth_schedule_u8_offset": 0x148,
        },
        "role": "frequency/resource hopping, not payload descrambling",
        "example_seed_0_first_40": list(gold_sequence(0, 40)),
    }


def verify_resource_envelope(image: RawArmImage) -> dict[str, Any]:
    expect_words(
        image,
        0x10050C90,
        (0xE5D670A0, 0xE3A02059, 0xE3A0103C, 0xE3A00001),
        "resource envelope allocation",
    )
    expect_words(
        image,
        0x10050CE0,
        (0xE3A00059, 0xE5850010, 0xE3A0003C, 0xE1C500B8),
        "resource envelope ID and length",
    )
    expect_words(
        image,
        0x10050CF0,
        (0xE1D609BA, 0xE1C501B8, 0xE1D609BC, 0xE2851018, 0xE1C501BA),
        "resource envelope first fields",
    )
    return {
        "function": RESOURCE_ENVELOPE,
        "allocated_bytes": 0x3C,
        "message_id": 0x59,
        "fields": {
            "+0x18": "mode/count from context +0x9a",
            "+0x1a": "frequency A from context +0x9c",
            "+0x1c": "frequency B from context +0x9e",
            "+0x1e": "mapped bandwidth A",
            "+0x20": "mapped bandwidth B",
        },
        "schedule_inline": False,
    }


def verify_downlink_tb_descriptor(image: RawArmImage) -> dict[str, Any]:
    require(
        sha256(image.read(DL_TB_PARSER, 0x1A0)) == DL_TB_PARSER_PREFIX_SHA256,
        "downlink TB parser prefix changed",
    )
    expect_words(
        image,
        0x100882B0,
        (0xE5970018, 0xE3500000, 0x0A000003, 0xE5970018, 0xE3500004, 0x8A000000, 0xE5D78018),
        "downlink TB-count range check",
    )
    expect_words(
        image,
        0x100882D0,
        (0xE3580001, 0xBA000001, 0xE3580004, 0xDA000008),
        "downlink TB-count assertion",
    )
    expect_words(
        image,
        0x10088328,
        (0xE0840104, 0xE0800184, 0xE287101C, 0xE0810180, 0xE1D000B4, 0xE3500008),
        "downlink TB descriptor stride",
    )
    # The same nested record supplies the MCS argument on two alternate paths.
    # This is an internal lookup, not a bit offset in an RF scheduling header.
    expect_words(image, 0x1008838C, (0xE0806101,), "nested record pointer in r6")
    for load, call in ((0x10088540, 0x10088558), (0x1008869C, 0x100886B4)):
        expect_words(image, load, (0xE5D61002,), "load MCS byte at nested record +2 into r1")
        require(image.branch_target(call) == 0x1006E854, "nested record no longer feeds TBS lookup")
    require(image.direct_branch_refs(DL_TB_PARSER) == [0x1008A44C], "downlink TB parser caller changed")
    return {
        "function": DL_TB_PARSER,
        "caller": 0x1008A44C,
        "tb_count_offset": 0x18,
        "tb_count_range": [1, 4],
        "first_descriptor_offset": 0x1C,
        "descriptor_stride": 0x68,
        "nested_count_offset": 0x04,
        "nested_count_max": 8,
        "nested_record_offset": 0x08,
        "nested_record_stride": 0x0C,
        "nested_tbs_lookup_mcs_byte": 2,
        "unresolved": ["rate-recovery fields", "RV", "N_cb", "HARQ combining", "CRC placement"],
    }


def verify_tb_submission(image: RawArmImage) -> dict[str, Any]:
    """Trace the by-value 24-byte scheduler record through the sole ID-7 caller."""
    builder = 0x1007B180
    require(image.direct_branch_refs(builder) == [0x1007D144], 'TB submission caller changed')
    # ARM EABI: r3 is the first word of the record. The 20 remaining bytes
    # are copied from caller sp+0x1e4 to the outgoing argument area.
    expect_words(image, 0x1007D124, (0xE3A02014, 0xE28D1F79, 0xE1A0000D), 'scheduler tail copy')
    require(image.branch_target(0x1007D130) == 0x1017CA50, 'scheduler struct copy changed')
    expect_words(image, 0x1007D134, (0xE59D020C, 0xE59D11B8, 0xE59D21BC, 0xE59D31E0), 'TB call arguments')
    expect_words(image, builder, (0xE92D000F, 0xE92D43F0, 0xE24DD024), '80-byte builder stack adjustment')
    expect_words(image, 0x1007B264, (0xE5DD0062, 0xE1A04005, 0xE1C501BE,
                                      0xE1DD05BE, 0xE1A04005, 0xE1C502B2,
                                      0xE59D004C, 0xE1A00180, 0xE1A04005, 0xE5850028,
                                      0xE1DD05BC, 0xE1A04005, 0xE1C502B0), 'message modulation, MCS and bit size')
    expect_words(image, 0x1007B254, (0xE0860187, 0xE5900004, 0xE1A04005, 0xE585002C), 'entry pointer lookup')
    # This size adjustment selects a table column, then maps that column
    # back to an MCS before regenerating the modulation class and byte count.
    for site, target in ((0x1007B12C, 0x1006E93C), (0x1007B140, 0x1006E89C),
                         (0x1007B158, 0x1006E900), (0x1007B168, 0x1006E854)):
        require(image.branch_target(site) == target, 'per-submission size adjustment changed')
    expect_words(image, 0x1007B150, (0xE1C451B2,), 'store revised MCS')
    expect_words(image, 0x1007B15C, (0xE1C401B0,), 'store revised modulation class')
    expect_words(image, 0x1007B170, (0xE1A001A7, 0xE5840000), 'store revised byte length')
    return {'message_id': 7, 'modulation_class_offset': 0x20, 'mcs_offset': 0x22,
            'length_bits_offset': 0x28, 'payload_pointer_offset': 0x2C,
            'buffer_index_fields': {'remainder_mod_8': 0x1C, 'quotient_by_8': 0x24},
            'note': 'internal buffer selection, not on-air symbol or bit indices'}


def verify_mac_records(image: RawArmImage) -> dict[str, Any]:
    """Pin the TX packing and RX length checks separately from RF bit order."""
    regions = (
        (0x1007b368, 0x30, '0fc06f23bb92d2d54ddd0c66bbb8dce28da4014bc01031efad763d28537d823d', '5/6-byte selector'),
        (0x1007ad88, 0x18, '9f86c107c0cf2fc4383aafdf970ee4a15c5080943421b466f368088da7895c1c', 'v2 channel'),
        (0x1007d6e0, 0x5c, '2be5e2cfeb691ce21b8b5ce88c3ae4ee2463e63a135d1d2b91c8f1bdf7fe21b5', 'record fields'),
        (0x1007deb8, 0x4c, 'a40907bae798a2744cacf28d5f06322a4e79da6d4a37fda8c6cb896dd3ae960c', 'record traversal'),
        (0x10088fe8, 0x44, '787d2ca677d862e668b09ae1bd93d80801423d15b56739963626eab0d7f05972', 'compact length'),
        (0x1007b5ec, 0x48, '3b4276261befd7dde42c4f51e5e13707a3407d6b257d91500ead09addf758aa3', 'compact item'),
        (0x101371b4, 0xfc, 'f728f925ef43afd7bf84cdb130bacc4f51796812016f22d58755118c754d693b', 'video encoder tag and counter'),
        (0x10135694, 0x38, '60a904c5e2cd7b63069994baf214af52749712ab0787e179c4340c874cfb7679', 'video decoder tag check'),
        (0x1013573c, 0x50, '5cb1228b6ee6893408dade91fc0f057419de3d29ec16cd61af0b318d31759a3a', 'video header consumption'),
        (0x1013708c, 0xf0, '34933564e1d17423c8451b652aabf56e40eabbb0bcf2131b71a783cd92937792', 'media TX counter and aligned span'),
        (0x1013352c, 0xe8, '6a90eff9dba40007fd6da7cd9b5b7ef7bb99f360a0e63aaab06c317726e3fce8', 'media RX span and Annex-B prefix restoration'),
        (0x1013717c, 0x38, 'a734e6d0941e015fdb0be39e4d2ce027aa0b5d69ecf227bb885b39af72e45a27', 'frame tail: u32 byte sum, u24 length, zero'),
        (0x1013763c, 0x14, '3f68d4297d4cbb5649f25686dc506e55729ed672411e8dfbaf6f28f4e0514287', 'append eight-byte frame tail'),
        (0x10135800, 0x10, '994e0fb5f21288a32dafb6690251ae51d2e266ddee7e05a94adaace373126295', 'frame tail discriminator'),
        (0x1013588c, 0x14, '8b70afc02320bd933291d196e1fbc32a25f62d595757617e2840bcd5f99d4eb0', 'remove frame tail from media extent'),
        (0x10152994, 0x94, '7512ad11d418055a92aeeb435b5c77a2a32405370d3ee056cc4ab4e26bec599f', 'accumulate sum of unsigned bytes'),
        (0x10133e28, 0x3c, '1b40f9392c4504b81360c5f639f08135e78b45c2003ee8ca4032942593f07530', 'compare accumulated byte sum and frame length'),
    )
    for address, size, expected, field in regions:
        require(sha256(image.read(address, size)) == expected, f'{field} changed at {address:#x}')
    return {'normal_header_bytes': 6, 'length_bits': 14, 'sequence_offset': 2,
            'fragment_index_offset': 4, 'final_bit': 7, 'channel_offset': 5,
            'compact_marker': 0x3c3c, 'compact_length_bias': 10000,
            'video_header_bytes': 8, 'video_tags': ['P', 'G', 'I', 'O'],
            'media_counter_bits': 24, 'media_block_bytes': 16,
            'frame_tail': {'bytes': 8, 'byte_sum_bits': 32, 'frame_length_bits': 24, 'end_marker': 0}}


def verify_media_transform(image: RawArmImage) -> dict[str, Any]:
    """Check the enabled media path and the distinct software CTR path in the saved image."""
    for start, count, digest, name in (
        (0x101368c0, 0x3c, '98d867e82dc01d7917f0d3316d0657a6bef9f00f960197f4243741976fe04d67', 'receiver dispatch'),
        (0x10139c8c, 0x6c, '9bdad6a508e032624b3f60243364c79ad1934c72703ba901268e203249cb8d53', 'runtime media configuration'),
        (0x100356b0, 0x144, '582ce23b9bb87b187a89f796131ed39806466e7f12986457dd450f4d41a39eb2', 'AP/CP shared configuration selector and state prefix assignment'),
        (0x1013eb94, 0x74, '286711522738149b5b66c13e79ecd7d9472dcc76e7f2bdb1144d97aa8717172e', 'per-record state and media calls'),
        (0x100d030c, 0x348, 'fe0db6008f5a59a2f063df95d62c0aaddf90988041b444559c966ac4ad0a9336', 'selector 1 state/key descriptors'),
        (0x100d0654, 0x1ec, '0d8a5f11e7b50855501308849e14e62d81a6308d63a50b55ccf8b3a10f8073c3', 'AES data descriptor'),
        (0x100cfae0, 0x48, 'a88727a01213d9da4bfc18e9702f053a72d2cd07c8076cef2671681cae96cd6f', 'six-word descriptor queue'),
        (0x1009e500, 0x94, '0878e6a159fcc70e9fb949e8e8b15c382832495458ed3050eb64b3703bd30d37', 'software counter increment'),
        (0x1009e598, 0x108, '138cab72692e6ef4124a636459d0d9566c4317b7d6354155d61989f124f62c51', 'software CTR loop'),
    ):
        require(sha256(image.read(start, count)) == digest, f'{name} changed at {start:#x}')
    task_id, name, _, entry = image.words(0x10181f34, 4)
    require((task_id, entry) == (0xa5, 0x1002d0ec) and image.read(name, 13) == b'MAC_MEDIA_TX\0',
            'unexpected V1 media ring producer')
    expect_words(image, 0x1002d4f0, (0xe2460008, 0xe1a01009), 'exclude local prefix from published length')
    for site, target in ((0x10082438, 0x101798c4), (0x1002d1b4, 0x10029dec),
                         (0x1002d204, 0x1008b28c), (0x1002d4f8, 0x1008b384), (0x10139a34, 0x1008b40c),
                         (0x10136990, 0x10135fe8), (0x101369f0, 0x10135624), (0x10136b38, 0x1017c9bc),
                         (0x101368c4, 0x10139c8c), (0x101368f4, 0x1013352c),
                         (0x101335e8, 0x1013eb94), (0x1013ebe4, 0x100cfd7c),
                         (0x1013ebf4, 0x100d0654), (0x100d04a8, 0x100cfae0),
                         (0x100d0644, 0x100cfae0), (0x100d0828, 0x100cfae0),
                         (0x1009e660, 0x1009cac0), (0x1009e668, 0x1009e500)):
        require(image.branch_target(site) == target, f'media or software AES call changed at {site:#x}')
    return {
        'record_producer': 'V1 MAC_MEDIA_TX, message 0x2004, ring pointer includes local 8-byte prefix; count excludes it',
        'media_setup_selector': 1, 'descriptor_cipher_mode': 2,
        'descriptor_format': 'Arm CryptoCell-compatible', 'requested_cipher': 'AES-256-CTR',
        'key_bytes': 32, 'initial_counter_block_bytes': 16,
        'record_counter_in_state': {'offset': 9, 'bytes': 3, 'byte_order': 'little'},
        'nonzero_algorithm_setter_supplies_state_bytes': [0,1,2,3,4,5,6,7],
        'not_assigned_by_setter_or_record_counter': [8,12,13,14,15],
        'state_loaded_per_processed_record': True,
        'software_ctr_next_block': 'increment bytes 0..7 as a big-endian integer',
        'hardware_cipher_output_verified': False,
    }


GOGGLES2_CP_SHA256 = 'e877b1e355f69cdfb781718fa606b8e537bcf661e742bbcbf147e2e75e2afb2a'


def verify_hlc_session_control(v1: RawArmImage, g2: RawArmImage) -> dict[str, Any]:
    """Check the HLC task, its setup path and its session indications in the pinned images."""
    def ldr_literal(image: RawArmImage, site: int, opcode: int) -> int:
        word = image.u32(site)
        require(word & 0xfffff000 == opcode, f'HLC literal load changed at {site:#x}')
        return image.u32(site + 8 + (word & 0xfff))

    for image, descriptor, entry, registration, source_load, source in (
        (v1, 0x10181ccc, 0x10055a5c, 0x1005ab28, 0x10059e54, b'../PigeonPs/custom/hlc/src/dji_hlc.c'),
        (g2, 0x10274338, 0x1019ecf8, 0x101ea804, 0x101e9c34, b'../../../../protocol/P1/src/dji_hlc_p1.c'),
    ):
        task_id, name, _, task_entry = image.words(descriptor, 4)
        require((task_id, task_entry) == (0x6f, entry) and image.read(name, 4) == b'HLC\0',
                'HLC task descriptor changed')
        expect_words(image, registration - 0x10, (0xe3a0106f,), 'HLC task ID at registration')
        require(ldr_literal(image, registration, 0xe59f1000) == entry, 'HLC registration entry changed')
        source_label = ldr_literal(image, source_load, 0xe59f3000)
        require(image.read(source_label, len(source) + 1) == source + b'\0', 'HLC initializer source changed')

    # The receive loops compare a message ID by successive subtractions. For
    # 0x3001 these are 0x51e+0x1ae9+0xffa (V1) and 0x534+0x1ad3+0xffa (G2).
    expect_words(v1, 0x10055cd4, (0xe300251e, 0xe5901010, 0xe0410002), 'V1 HLC message ID base')
    expect_words(v1, 0x10055e04, (0xe3012ae9, 0xe0401002), 'V1 HLC high IDs')
    expect_words(v1, 0x10055e70, (0xe3000ffa, 0xe0510000, 0x0a00000d), 'V1 HLC type 0x3001')
    expect_words(g2, 0x1019ed7c, (0xe5948010, 0xe3001534, 0xe0480001), 'G2 HLC message ID base')
    expect_words(g2, 0x1019ef50, (0xe3012ad3, 0xe0401002), 'G2 HLC high IDs')
    expect_words(g2, 0x1019ef90, (0xe3000ffa, 0xe0510000, 0x0a00000a), 'G2 HLC type 0x3001')

    # V1 preserves the task argument from entry and passes it with the received
    # message. G2 forwards the message and selects one of two context getters.
    expect_words(v1, 0x10055a5c, (0xe92d4001, 0xe24ddf42), 'V1 HLC saves its argument')
    expect_words(v1, 0x10055ac8, (0xe59d0108, 0xe58d00a0), 'V1 HLC retains the supplied context')
    expect_words(v1, 0x10055c6c, (0xe58d0100, 0xe59d0100, 0xe58d00f8), 'V1 HLC receive result')
    expect_words(v1, 0x10055eb8, (0xe59d00a0, 0xe59d10f8), 'V1 context and message arguments')
    expect_words(g2, 0x1019ed2c, (0xe58d0018, 0xe59d4018), 'G2 HLC receive result')
    expect_words(g2, 0x1019efcc, (0xe1a00004,), 'G2 HLC message argument')
    expect_words(g2, 0x101bd738, (0xe1a07000,), 'G2 dispatcher saves the message')
    expect_words(g2, 0x101bdba8, (0xe1a00007,), 'G2 indication receives the message')
    expect_words(g2, 0x101b7bb0, (0xe2009003, 0xe3590003, 0x1a000002), 'G2 context selection')
    for getter in (0x10112d08, 0x10112d10):
        require(g2.u32(getter) & 0xfffff000 == 0xe59f0000 and g2.u32(getter + 4) == 0xe12fff1e,
                'G2 context getter no longer returns a literal directly')

    # Each switch uses ADDLO pc,pc,r0,LSL #2. Its first branch is at pc+8.
    for image, switch, count, operation, bias, block in (
        (v1, 0x10060100, 0x2f, 0x1a, 0, 0x10063d20),
        (g2, 0x101bd790, 0x5b, 0x1a, 0, 0x101bdba4),
        (v1, 0x10051e7c, 0x3d, 0x22, 6, 0x10054034),
        (g2, 0x1022acec, 0x0c, 9, 0, 0x1022ae7c),
    ):
        expect_words(image, switch - 4, (0xe3500000 | count, 0x308ff100), 'operation switch')
        slot = switch + 8 + 4 * (operation - bias)
        require(image.u32(slot) >> 24 == 0xea and image.branch_target(slot) == block, 'operation target changed')
    expect_words(v1, 0x10051e74, (0xe2400006,), 'V1 MAC command switch bias')
    expect_words(v1, 0x10055e18, (0xe30029e4, 0xe0401002), 'V1 HLC MAC command ID range')
    expect_words(v1, 0x10055e4c, (0xe3010103, 0xe0510000, 0x1a000f40, 0xea0000d2), 'V1 type 0x2005')

    # Read just the identifier at each diagnostic reference, never its arguments.
    for image, site, adr, displacement, prefix, label in (
        (v1, 0x10054088, 0xe28f0fe7, 0x39c, 6, b'UAV_SESSION_KEY_IND'),
        (g2, 0x101b7c00, 0xe28f0d0e, 0x380, 0, b'recv_session_key_ind'),
    ):
        expect_words(image, site, (adr,), 'PC-relative indication label')
        require(image.read(site + 8 + displacement + prefix, len(label)) == label, 'indication label changed')
    update_assertion = ldr_literal(g2, 0x1022a010, 0xe59f2000)
    label = b'pt_session_key_update'
    require(g2.read(update_assertion + 26, len(label)) == label, 'G2 update identifier changed')

    # Only the offline task configuration is needed to resolve the V1 post.
    # MAC retains the HLC context; the HLC initializer writes the configured
    # task ID at the displacement that the MAC post helper reads later.
    for image, descriptor, entry in ((v1, 0x10181cb0, 0x10089e9c), (g2, 0x10274300, 0x1020d690)):
        task_id, name, _, task_entry = image.words(descriptor, 4)
        require((task_id, task_entry) == (0x9f, entry) and image.read(name, 4) == b'MAC\0',
                'MAC sender task descriptor changed')
    ram = decompress_scatter(v1)
    hlc_config = ldr_literal(v1, 0x1005aae0, 0xe59f0000)
    mac_config = ldr_literal(v1, 0x1005aae8, 0xe59f0000)
    for config, registration_site in ((hlc_config, 0x1005ab14), (mac_config, 0x1005aaf0)):
        registered_context = ldr_literal(v1, registration_site, 0xe59f0000)
        require(int.from_bytes(ram_read(ram, config, 4), 'little') == registered_context,
                'V1 initializer and task registration disagree on context')
    require(ram_read(ram, mac_config + 4, 4) == ram_read(ram, hlc_config, 4), 'V1 MAC peer is not the HLC context')
    require(int.from_bytes(ram_read(ram, hlc_config + 0x12, 2), 'little') == 0x6f, 'V1 configured HLC queue changed')
    expect_words(v1, 0x10059dfc, (0xe1d501b2, 0xe58d0014), 'V1 HLC initializer task ID')
    dest_offset = ldr_literal(v1, 0x10059e94, 0xe59f0000) + 4
    expect_words(v1, 0x10059e9c, (0xe2801004,), 'V1 destination offset base')
    expect_words(v1, 0x10059ea8, (0xe1811941, 0xe59d0014, 0xe18100b4), 'V1 HLC task ID store')
    require((dest_offset | (dest_offset >> 18)) == ldr_literal(v1, 0x1005b2e0, 0xe59f0000),
            'V1 poster does not read the configured task ID')
    expect_words(v1, 0x100796f0, (0xe5985000, 0xe5989004), 'V1 MAC and peer from startup config')
    expect_words(v1, 0x1007970c, (0xe3030b5c, 0xe7809005), 'V1 MAC saves its peer context')
    expect_words(v1, 0x10081e5c, (0xe3030b5c, 0xe7900005, 0xe58d0018), 'V1 MAC reuses its peer context')
    expect_words(v1, 0x10082024, (0xe59da020, 0xe3030001, 0xe58a0010), 'V1 receive envelope')
    expect_words(v1, 0x10082168, (0xe59d0018, 0xe59d1020), 'V1 MAC posts this envelope with its peer context')
    expect_words(v1, 0x1005b2e4, (0xe19010b4, 0xe28d0004), 'V1 post destination and object arguments')

    expect_words(g2, 0x1006b110, (0xe3550005, 0x1a00006c), 'G2 control-record selector')
    expect_words(g2, 0x1006b128, (0xe58d0018, 0xe59d7018, 0xe3030001, 0xe5870010), 'G2 receive envelope')
    expect_words(g2, 0x1006b1fc, (0xe1d700b8, 0xe5941010, 0xe1500001, 0x1a00000e), 'G2 completed record length')
    expect_words(g2, 0x1006b238, (0xe3a0106f, 0xe28d0018), 'G2 HLC queue ID and object slot')
    expect_words(g2, 0x10269554, (0xe3a00000, 0xe5890000), 'G2 queue accepts ownership')
    expect_words(g2, 0x101b724c, (0xe3a0001a, 0xe5c40000), 'G2 outgoing operation')
    expect_words(g2, 0x101addc8, (0xe3020002, 0xe5840010), 'G2 outgoing control envelope')

    for image, calls in (
        (v1, (
            (0x1005aae4, 0x10059dd8), (0x1005a3a4, 0x1009e0cc),  # HLC setup
            (0x1009e21c, 0x100356b0), (0x1009e304, 0x100356b0), (0x1005ab34, 0x10177b8c),
            (0x10055c68, 0x10178f74), (0x10055ec0, 0x1005fde4),  # receive, type 0x3001
            (0x10063fd4, 0x100356b0), (0x1006407c, 0x100356b0),
            (0x100561b4, 0x10051ddc), (0x10054650, 0x100356b0), (0x10054714, 0x100356b0),  # type 0x2005
            (0x1008a140, 0x10081e28), (0x10081fe4, 0x10179354), (0x10082170, 0x1005b2d4),
            (0x1005b2ec, 0x101798c4), (0x1005aaec, 0x100796dc),  # MAC config and queue post
            (0x100568fc, 0x1004ccc4), (0x1004cd18, 0x100356b0),  # HLC reset retains context
        )),
        (g2, (
            (0x101ea778, 0x101e9bb0), (0x101ea130, 0x10114f70), (0x10114f78, 0x10114d78),  # HLC setup
            (0x10114f4c, 0x1011499c), (0x10114aa0, 0x1023a300), (0x101ea810, 0x10021018),
            (0x1019ed28, 0x10196d40), (0x1019efd0, 0x101bd730), (0x101bdbac, 0x101b7b94),  # type 0x3001
            (0x101b7bbc, 0x10112d10), (0x101b7bc8, 0x10112d08), (0x101b7dd0, 0x1023a300),
            (0x101b7e18, 0x1023a300), (0x101b7e84, 0x1023a300),
            (0x1019fa78, 0x1022b504), (0x1022b630, 0x1022ac54), (0x1022ae84, 0x10229f84),
            (0x10229f90, 0x10112d08), (0x1022a06c, 0x1023a300),  # update branch
            (0x1020e6ec, 0x1006b528), (0x1006b550, 0x1006b010), (0x1006b124, 0x10268f00),
            (0x1006b240, 0x10196b04), (0x101bda38, 0x101b7990), (0x101b7440, 0x101ade30),
        )),
    ):
        for site, target in calls:
            require(image.u32(site) >> 24 == 0xeb and image.branch_target(site) == target,
                    f'HLC session call changed at {site:#x}')
    return {'task': 'HLC', 'task_id': 0x6f, 'message_type': 0x3001, 'operation': 0x1a,
            'rx_producer': 'MAC task 0x9f', 'v1_post_destination': 'HLC, from stock initialization',
            'g2_post_destination': 'HLC, literal task ID', 'tx_control_type': 0x2002,
            'role': 'conditional session configuration during HLC setup and on control messages',
            'context_allocator_identified': False, 'live_media_startup_proven': False}


def compare_media_routes(v1: RawArmImage, g2: RawArmImage) -> dict[str, Any]:
    """Check stock control flow and descriptor formats, not any live configuration values."""
    require(sha256(v1.data) == CP_SHA256, 'unexpected V1 RTOS image')
    require(sha256(g2.data) == GOGGLES2_CP_SHA256, 'unexpected Goggles 2 RTOS image')
    for start, length, digest, label in (
        (0x100b7c84, 0x44, 'f6cef6a868e6bdbf4ae69f5868f84b5e2b37000318e0c396503512e664c22d71', 'decoder dispatch'),
        (0x100bf848, 0x70, '155d3c9a4bb0ae6bd1c058b3116ea4e623a190898e98c86b84bc1f7e2dd6b8c0', 'codec context refresh'),
        (0x100b1cec, 0x100, '6a9c08ce2f2d0771bc5ab1e669b8ccfeaa9604f1aeddef4dec0b44038d5ca1f6', 'record transform'),
        (0x101f2e54, 0x1c, '5db33faea95e56bd9c277e965c20bc0dc0fcf9fab4ebfe327b1d90c9cb246d24', 'MAC backend selection'),
        (0x101f2f40, 0x44, '096f340563dd12a591f362048c0e2fa2c763cc935dade05d7115b21c698d9d95', 'MAC hardware calls'),
        (0x101f2e60, 0x94, 'c60659fad42c3512cc41739e9af4c42a716b2341d104759c50d2e74d2618dd36', 'MAC hardware key sizes'),
        (0x1023a300, 0x154, '85f6462f06f489149718f91221088db93dcc53fdc66bdd6706f9c0d3b1486715', 'P1 shared configuration setter'),
    ):
        require(sha256(g2.read(start, length)) == digest, f'Goggles 2 {label} changed')
    for old, later, length in ((0x1013eb94, 0x100c98dc, 0x50),  # record counter and arguments
                               (0x100d030c, 0x101460d4, 0x348),  # selector 1 descriptor builder
                               (0x100d0654, 0x1014641c, 0x1d4),  # input/output descriptor fields
                               (0x100cfae0, 0x101458a8, 0x48)):  # queue writer
        require(v1.read(old, length) == g2.read(later, length), f'hardware path differs at {later:#x}')
    for site, target in ((0x100b7c88, 0x100bf848), (0x100b7cbc, 0x100b1cec),
                         (0x100b7cc4, 0x101e2efc), (0x100b1dc0, 0x100c98dc),
                         (0x100c992c, 0x10145b44), (0x100c993c, 0x1014641c),
                         (0x101f2f60, 0x10145b44), (0x101f2f74, 0x1014641c)):
        require(g2.branch_target(site) == target, f'Goggles 2 call changed at {site:#x}')
    require(g2.direct_branch_refs(0x100b1cec) == [0x100b7cbc], 'codec receive callers changed')
    require(g2.direct_branch_refs(0x10145b44) == [0x100c992c, 0x101f2f60], 'hardware setup callers changed')
    # Resolve only the source-file label associated with the MAC routine's input assertion.
    source_label = g2.u32(0x101f2e30+8+0x224)
    label = b'../../../../protocol/P1/src/dji_mac.c\0'
    require(g2.read(source_label, len(label)) == label, 'unexpected second hardware caller source')
    return {
        'goggles2_cp_sha256': GOGGLES2_CP_SHA256,
        'hlc_session_control': verify_hlc_session_control(v1, g2),
        'same_selector_1_descriptor_bytes': 0x348,
        'v1_codec_enable': 'normalized runtime algorithm selector',
        'goggles2_codec_enable': 'zero after the traced context refresh',
        'goggles2_tagged_prefix_chars': 'PGXISR', 'v1_tagged_prefix_chars': 'PGOI',
        'goggles2_second_hardware_caller': 'P1 MAC',
        'goggles2_mac_hardware_key_sizes_bytes': [16, 32],
        'same_media_session_proven': False,
        'goggles3_reachability_proven_by_this_comparison': False,
    }


def verify(cp_path: Path) -> dict[str, Any]:
    image = RawArmImage(cp_path)
    require(sha256(image.data) == CP_SHA256, f"unexpected cp_RTOS SHA-256: {sha256(image.data)}")
    return {
        "cp_sha256": CP_SHA256,
        "gold_hopping": verify_gold_hopping(image),
        "resource_envelope": verify_resource_envelope(image),
        "downlink_tb_descriptor": verify_downlink_tb_descriptor(image),
        "tb_submission": verify_tb_submission(image),
        "mac_records": verify_mac_records(image),
        "media_transform": verify_media_transform(image),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--cp", type=Path, default=DEFAULT_CP)
    parser.add_argument('--goggles2-cp', type=Path, help='compare the checksum-pinned Goggles 2 Pigeon RTOS code')
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    result = verify(args.cp)
    if args.goggles2_cp:
        result['goggles2_media_routes'] = compare_media_routes(RawArmImage(args.cp), RawArmImage(args.goggles2_cp))
    if args.json:
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(f"verified {args.cp} ({CP_SHA256})")
        print("Gold generator: 31-bit LTE-form recurrence, Nc=1600, 40 output bits")
        print("confirmed consumer role: two-choice frequency/bandwidth hopping schedule")
        print("resource envelope: ID 0x59, 60 bytes, frequencies/bandwidths only")
        print("downlink descriptor: 1..4 TBs, stride 0x68, up to eight 0x0c nested records; "
              "nested byte +2 supplies MCS to the TBS lookup")
        print('MAC submission 7: final modulation class, MCS and TB bit length at +0x20/+0x22/+0x28; '
              'the scheduler can revise the MCS for an individual submission')
        print('Pigeon six-byte MAC records and eight-byte video encoder headers: static anchors verified')
        print('Media path: CryptoCell-compatible AES-256-CTR setup, 16-byte state, 24-bit record counter')
        if args.goggles2_cp:
            print('Goggles 2: matching hardware descriptor builder; distinct codec-enable and P1 MAC dispatch paths')
            print('V1 and Goggles 2: HLC setup and session indication (type 0x3001, operation 0x1a) can reach the setter')
            print('Control producer: MAC task 0x9f posts type 0x3001 to HLC task 0x6f on both builds')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
