"""Verify the stock fw1600 G3 compressed-stream and decoded-output paths in local ELFs."""
import argparse
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
from elftools.elf.elffile import ELFFile
from elftools.elf.relocation import RelocationSection

from tools.verify_tbs_map import require, sha256


HASHES = {
    'dji_media_server': '11772b2de713755926e0caf468ae5beba3578386dcf1bd5de205b47fce084b3c',
    'libWorkModeLiveview.so': 'fb5a73bdafe264a38660716b55fa34438f2ee65b4f548b08e7cc9cdd7004a469',
    'libOmxWlVdecSource.so': 'f5e8649e3677db7b2e8955487389d6bc5fc708ca6dd482bfe24c0295b5bee82b',
    'libduml_frwk.so': '917f9fbfdaf977d7b323a577e8edd27272112d96152aa435df64597323a11c36',
    'libwl_codec.so': 'd0b6a3a9afa63ba8970f4fefda901d58be618edcf00c2e10b9802f4066bd53d4',
    'libduml_vcodec.so': '43e3a531a9eaf8b247872b4d48524d366d8d30b70afae2f0a05bc22098c5e57d',
    'libduml_hal.so': 'a0eae435c39b1740de007235fce3cdffb20e86b9682491021308e653c93dfa1f',
    'libduml_util.so': '1df8a73e315c8282fdb85633e9b073a46301af9fe3cff90a6dbd6848ea6c63fb',
    'libOmxDuss.so': '629d24afede3d93f988c9e575b6d3a8a92073d0a92cda4a6897d862c1141c7e1',
}


def ndk_readelf():
    tool = shutil.which('llvm-readelf')
    if tool:
        return tool
    ndk = Path(os.environ.get('ANDROID_NDK_HOME', '/opt/homebrew/share/android-ndk'))
    return next(ndk.glob('toolchains/llvm/prebuilt/*/bin/llvm-readelf'), None)


class StockELF:
    def __init__(self, path, expected_hash=None):
        raw = path.read_bytes()
        require(sha256(raw) == (expected_hash or HASHES[path.name]), f'unexpected stock binary: {path}')
        self.elf = ELFFile(BytesIO(raw))
        self.code = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
        text = self.elf.get_section_by_name('.text')
        self.text_base, self.text = text['sh_addr'], text.data()
        self.symbols = self.elf.get_section_by_name('.dynsym')
        plt = self.elf.get_section_by_name('.plt')
        self.plt_base = plt['sh_addr']+32
        jump_slots = self.elf.get_section_by_name('.rela.plt')
        self.imports = [self.symbols.get_symbol(r['r_info_sym']).name for r in jump_slots.iter_relocations()]
        self.relocations = {}
        for section in self.elf.iter_sections():
            if isinstance(section, RelocationSection):
                symbols = self.elf.get_section(section['sh_link'])
                for relocation in section.iter_relocations():
                    if relocation['r_info_sym']:
                        self.relocations[relocation['r_offset']] = symbols.get_symbol(relocation['r_info_sym']).name
        # Some Android binaries use APS2-packed .rela.dyn; pyelftools exposes
        # that section as bytes. LLVM decodes its symbol relocations directly.
        dynamic = self.elf.get_section_by_name('.rela.dyn')
        if dynamic is not None and dynamic.data().startswith(b'APS2'):
            tool = ndk_readelf()
            require(tool is not None, 'llvm-readelf is required for Android packed relocations')
            listing = subprocess.check_output([tool, '-rW', path], text=True)
            for m in re.finditer(r'^\s*([0-9a-f]+)\s+[0-9a-f]+\s+R_AARCH64_\w+\s+[0-9a-f]+\s+(\S+)\s+\+', listing, re.M):
                self.relocations[int(m[1], 16)] = m[2]

    def instruction(self, address):
        offset = address-self.text_base
        require(0 <= offset <= len(self.text)-4, 'instruction outside .text')
        return next(self.code.disasm(self.text[offset:offset+4], address))

    def check_instruction(self, address, mnemonic, operands):
        insn = self.instruction(address)
        require((insn.mnemonic, insn.op_str) == (mnemonic, operands), f'unexpected instruction at {address:#x}')

    def check_export(self, name, address):
        symbols = self.symbols.get_symbol_by_name(name) or []
        require(any(s['st_value'] == address and s['st_shndx'] != 'SHN_UNDEF' for s in symbols),
                f'missing definition for {name} at {address:#x}')

    def plt_name(self, target):
        offset = target-self.plt_base
        if offset < 0 or offset%16 or offset//16 >= len(self.imports):
            return None
        return self.imports[offset//16]

    def check_plt_call(self, address, name):
        insn = self.instruction(address)
        require(insn.mnemonic in ('b', 'bl'), f'not a direct call or tail call at {address:#x}')
        target = int(insn.op_str.removeprefix('#'), 0)
        require(self.plt_name(target) == name, f'call at {address:#x} does not resolve to {name}')

    def branches_to(self, destinations):
        refs = {dst: [] for dst in destinations}
        for offset, (word,) in enumerate(struct.iter_unpack('<I', self.text)):
            if word & 0x7c000000 != 0x14000000:
                continue
            site = self.text_base + 4*offset
            immediate = word & 0x3ffffff
            if immediate & 0x2000000:
                immediate -= 0x4000000
            target = site + 4*immediate
            if target in refs:
                refs[target].append(site)
        return refs

    def listing(self, start, size):
        offset = start-self.text_base
        lines = []
        for i in self.code.disasm(self.text[offset:offset+size], start):
            extra = ''
            if i.mnemonic in ('bl','b'):
                name = self.plt_name(int(i.op_str.removeprefix('#'), 0))
                if name:
                    extra = f' ; {name}'
            lines.append(f'0x{i.address:x}: {i.mnemonic} {i.op_str}{extra}')
        require(len(lines)*4 == size, f'incomplete function disassembly at {start:#x}')
        return lines


def verify_wlm(directory):
    image = StockELF(directory/'libwlm.so', '0f6294c7740fb4394305e3e5c99721ec900e0d22362b2b5219f6b36a62d08bc2')
    raw = (directory/'wlm_cfg.json').read_bytes()
    require(sha256(raw) == 'b505dd41badfdcefd1d2daa691869ca6390a8f6ef3b7d1202b925630c407b453', 'unexpected WLM profile')
    module = json.loads(raw)['wl_manager_library']['modules']['0x1c07']
    data = module['datas']['data0']
    require(data['link_sdr'] == {'enable': True, 'input': 0} and 'link_lte' not in data and
            not data['from_usb_multi'] and 'b_lv2_rm_header' not in data, 'unexpected liveview1 input')
    for address, op, operands in (
        (0xb4d8, 'bl', '#0x11544'), (0x118c0, 'bl', '#0x10b8c'), (0x10c08, 'ldr', 'x8, [x8, #0x20]'),
        (0x10c14, 'blr', 'x8'), (0x220f4, 'mov', 'w8, w20'), (0x2214c, 'str', 'w8, [x19, #0x14]'),
        (0x372a4, 'blr', 'x8'), (0x37430, 'bl', '#0x37e38'), (0x37518, 'strb', 'w8, [x28, #0xd]'),
        (0x386ec, 'blr', 'x8'), (0x38880, 'bl', '#0x37e38'), (0x36b04, 'cbz', 'w8, #0x36af8'),
        (0x36b24, 'str', 'w21, [x19, #0x14]'), (0xe84c, 'strb', 'wzr, [x8, #0x5ac]'),
    ):
        image.check_instruction(address, op, operands)
    image.check_plt_call(0x220cc, 'usbpri2_recv')
    image.check_plt_call(0x36b1c, 'memcpy')
    return {'transport': module['channels'][0], 'sdr_only': 'direct read',
            'hybrid_v2': 'selected list segment', 'configured_6d_header_removal': False,
            'runtime_mode_observed': False}


def verify_ion_ingress(path, framework):
    """Follow the host slot address to USB request metadata, and the completion length back."""
    digest = '4c9fc67ab1304026d2f720c2665c7d7fb4b35dc85e3e45e2e322e18661b23b37'
    usb = StockELF(path, digest)
    framework.check_plt_call(0x10329c, 'duss_hal_mem_get_phys_addr')
    framework.check_instruction(0x1030d8, 'add', 'x8, x9, x8')
    framework.check_instruction(0x5104c, 'ldr', 'x1, [x21, #0x10]')
    framework.check_instruction(0x47900, 'cbz', 'w8, #0x47964')
    framework.check_instruction(0x4795c, 'ldr', 'w0, [x19]')
    usb.check_export('libusb_bulk_transfer_ion', 0xcac0)
    usb.check_export('linux_usbfs_backend', 0x2f830)
    require(usb.relocations.get(0x2fb98) == 'usbi_backend' and
            usb.relocations.get(0x2f630) == 'linux_usbfs_backend', 'unexpected USB host backend')
    submit_slot = next(r for r in usb.elf.get_section_by_name('.rela.dyn').iter_relocations()
                       if r['r_offset'] == 0x2f830 + 0xd8)
    require(submit_slot['r_info_type'] == 1027 and submit_slot['r_addend'] == 0xf2b4,
            'unexpected bulk submit relocation')
    rodata = usb.elf.get_section_by_name('.rodata')
    bulk_offset, = struct.unpack_from('<i', rodata.data(), 0x160e8 - rodata['sh_addr'] + 2*4)
    require(0x160e8 + bulk_offset == 0xf2f8, 'unexpected bulk type dispatch')
    # The completion table indexes Linux URB status + 121; zero is success.
    success_offset, = struct.unpack_from('<i', rodata.data(), 0x162d8 - rodata['sh_addr'] + 121*4)
    require(0x162d8 + success_offset == 0x1103c, 'unexpected successful URB dispatch')
    for address, op, operands in (
        (0xcac0, 'mov', 'w6, #2'), (0xcac4, 'mov', 'w7, #1'), (0xcac8, 'b', '#0xc8f0'),
        (0xc96c, 'strb', 'w27, [x19, #9]'), (0xc974, 'str', 'w22, [x19, #0x14]'),
        (0xc988, 'stp', 'x8, x24, [x19, #0x28]'), (0xc998, 'strb', 'w23, [x19, #0x3c]'),
        (0xab00, 'sub', 'x22, x20, #0x70'), (0xace4, 'ldr', 'x8, [x8, #0xd8]'), (0xacec, 'blr', 'x8'),
        (0xf318, 'b', '#0x10584'), (0x105bc, 'ldrb', 'w28, [x19, #0xac]'),
        (0x10798, 'strb', 'w8, [x9, #1]'), (0x107a8, 'madd', 'x8, x21, x10, x8'),
        (0x107c0, 'str', 'x8, [x9, #0x10]'), (0x10800, 'str', 'w8, [x9, #0x18]!'),
        (0x10848, 'cmp', 'w28, #1'), (0x10860, 'b', '#0x108f4'),
        (0x10dfc, 'ldr', 'w8, [x25, #0x1c]'), (0x10e04, 'add', 'w8, w9, w8'),
        (0x10e08, 'str', 'w8, [x19, #0x38]'), (0x11048, 'b.ne', '#0x112f4'),
        (0x11068, 'b', '#0x113fc'), (0x113fc, 'ldr', 'x0, [x22]'), (0x11418, 'str', 'xzr, [x22]'),
        (0x11444, 'b', '#0x114f4'), (0xafa4, 'ldr', 'w8, [x19, #0x38]'),
        (0xafb0, 'str', 'w8, [x19, #0x88]'), (0xafe0, 'blr', 'x8'),
        (0xc97c, 'adrp', 'x9, #0xc000'), (0xc980, 'add', 'x9, x9, #0x660'),
        (0xc984, 'str', 'x9, [x19, #0x20]'), (0xc660, 'ldr', 'x8, [x0, #0x28]'),
        (0xc670, 'str', 'w9, [x8]'), (0xca28, 'ldr', 'w8, [x19, #0x18]'), (0xca2c, 'str', 'w8, [x21]'),
        (0xaa50, 'tbz', 'w8, #1, #0xaa60'), (0xaa60, 'sub', 'x20, x19, #0x70'),
    ):
        usb.check_instruction(address, op, operands)
    for address, name in ((0xc95c, 'libusb_alloc_transfer'), (0xc9ac, 'libusb_submit_transfer'),
                          (0xc9e8, 'libusb_handle_events_completed'), (0x108f4, 'ioctl'),
                          (0x10bd4, 'ioctl'), (0x11400, 'free'), (0x114f4, 'usbi_handle_transfer_completion'),
                          (0xa9c4, 'calloc'), (0xca7c, 'libusb_free_transfer'), (0xaa78, 'free')):
        usb.check_plt_call(address, name)
    return {'usb_sha256': digest, 'host_backend': 'linux_usbfs_backend',
            'request_buffer': 'host HAL physical slot base + accumulated bytes + per-URB displacement',
            'actual_bytes': 'sum of completed URB actual lengths, separate from request capacity',
            'normal_release': 'free bulk URB metadata, notify sync caller, copy count, free transfer; host slot retained',
            'timeout_with_bytes': 'framework returns the partial count',
            'peer_buffer_address_or_session_observed': False}


def verify(directory, inventory=None, wlm_directory=None, usb_library=None):
    images = {name: StockELF(directory/name) for name in HASHES}
    for binary, calls in {
        'dji_media_server': [(0x17ca4,'_ZN3dji18MediaServiceConfig15supportLiveviewEv'),
                             (0x1a010,'dlopen'), (0x1a040,'duss_log_gen_head'),
                             (0x1a064,'duss_log_print'), (0x1a070,'dlsym')],
        'libOmxWlVdecSource.so': [(0x98fc,'duss_wl_create_channel'), (0x9238,'duss_wl_recv_on'),
                                 (0x9f68,'duss_wl_recv'), (0x8778,'duss_wl_channel_create_codec')],
        'libduml_frwk.so': [(0x4f054,'libusb_claim_interface'), (0x478d4,'libusb_bulk_transfer_ion'),
                            (0x100fc8,'duss_hal_mem_alloc'), (0x100ff4,'duss_hal_mem_map'),
                            (0x103e44,'duss_osal_sema_post'), (0x1043dc,'duss_osal_sema_wait'),
                            (0x1033b0,'libwlm_channel_recv'), (0x103dfc,'duss_osal_get_master_sync_time'),
                            (0x103e3c,'wl_update_moduleinfo'), (0x1046d0,'wl_parse_ondemandI_sei'),
                            (0x1048bc,'wl_parse_sps_nalu')],
        'libwl_codec.so': [(0x23208,'wl_codec_vdec_recv'), (0x216bc,'wl_codec_vdec_alp_er'),
                           (0x219e0,'duss_hal_vdec_decstrm'), (0x21ecc,'duss_hal_vdec_decstrm')],
        'libduml_vcodec.so': [(0x3a0b0,'DecInit'), (0x3ad90,'DecPictureConsumed'), (0x3aff4,'DecDecode')],
    }.items():
        for address, target in calls:
            images[binary].check_plt_call(address, target)

    framework = images['libduml_frwk.so']
    for address, op, operands in (
        (0x1030e8, 'bl', '#0x54e70'), (0x54e84, 'bl', '#0x50cf0'), (0x51064, 'bl', '#0x47880'),
        (0x4ec9c, 'ldrb', 'w9, [x8, #2]'), (0x4eca8, 'str', 'w9, [x19, #0x14]'),
        (0x51054, 'ldr', 'w3, [x24, #0x14]'), (0x478e4, 'ldrsw', 'x0, [x19]'),
        (0x100544, 'mov', 'w8, #0x100000'), (0x100550, 'str', 'w8, [x19, #0x548]'),
        (0x102f10, 'strb', 'w9, [sp, #0x148]'), (0x1030dc, 'stp', 'x24, x8, [sp, #0x150]'),
        (0x1030ec, 'mov', 'w28, w0'), (0x1035d4, 'ldr', 'w28, [sp, #0x134]'),
        (0x103a40, 'str', 'w8, [x19, #0x114]'), (0x103c8c, 'str', 'w8, [x9, #0x40]'),
        (0x104588, 'ldr', 'w23, [x8, #0x40]'), (0x1024a4, 'str', 'wzr, [x10]'),
    ):
        framework.check_instruction(address, op, operands)
    for name, address in [('duss_wl_create_channel',0xd75f4), ('duss_wl_recv',0xd7fa4),
                          ('duss_wl_channel_create_codec',0xd7a60)]:
        framework.check_export(name, address)
    require(framework.relocations.get(0x26ea98) == 'wl_codec_vdec_recv_api', 'wireless receive callback changed')
    framework.check_instruction(0x100914, 'adrp', 'x9, #0x26e000')
    framework.check_instruction(0x100918, 'ldr', 'x9, [x9, #0xa98]')
    framework.check_instruction(0x100928, 'stp', 'x9, x19, [x20, #0x60]')
    framework.check_instruction(0x104d8c, 'ldp', 'x8, x0, [x19, #0x60]')
    framework.check_instruction(0x104d98, 'blr', 'x8')
    framework.check_instruction(0x103dd8, 'b.ne', '#0x103e40')
    framework.check_instruction(0x103e38, 'mov', 'x6, xzr')
    util = images['libduml_util.so']
    util.check_export('wl_update_moduleinfo',0x4a5b4)
    sei_call = util.instruction(0x4a62c)
    require(sei_call.mnemonic == 'bl', 'expected local SEI parser call')
    util.check_export('wl_parse_ondemandI_sei', int(sei_call.op_str.removeprefix('#'), 0))

    codec = images['libwl_codec.so']
    codec.check_export('wl_codec_vdec_recv_api', 0x23208)
    codec.check_export('wl_codec_vdec_recv', 0x2106c)
    require(codec.relocations.get(0x50128) == 'wl_codec_vdec_recv', 'VDEC operations table changed')
    codec.check_instruction(0x1a8fc, 'str', 'x10, [x21, #0x40]')
    framework.check_instruction(0xd7fc0, 'ldr', 'x3, [x8, #0x10]')
    framework.check_instruction(0xd7fd0, 'br', 'x3')
    codec.check_instruction(0x21864, 'stp', 'x8, xzr, [sp, #0x50]')  # frame buffer, NULL
    codec.check_instruction(0x21e68, 'stp', 'xzr, x8, [sp, #0x50]')  # NULL, compressed stream
    hal = images['libduml_vcodec.so']
    hal.check_export('duss_hal_vdec_decstrm', 0x748c)
    require(hal.relocations.get(0x5f7e8) == 'vdec_decode', 'decoder HAL method changed')
    hal.check_instruction(0x3791c, 'ldr', 'x9, [x9, #0x7e8]')
    hal.check_instruction(0x37930, 'str', 'x9, [x8, #0x50]')
    hal.check_instruction(0x74e0, 'ldr', 'x8, [x21, #0x50]')
    hal.check_instruction(0x74ec, 'blr', 'x8')
    hal.check_instruction(0x3a0a4, 'add', 'x1, x20, #0x578')  # output of DecInit
    hal.check_instruction(0x3afec, 'ldr', 'x0, [x25, #0x578]')  # instance for DecDecode
    hal.check_instruction(0x3aff0, 'add', 'x1, sp, #0x28')
    images['libduml_hal.so'].check_export('duss_hal_device_open', 0x23a60)

    mode = images['libWorkModeLiveview.so']
    mode.check_export('createWorkModeLiveview', 0x15c08)
    mode.check_instruction(0x1671c, 'adrp', 'x9, #0x45000')
    mode.check_instruction(0x16720, 'add', 'x9, x9, #0x470')
    strings = mode.elf.get_section_by_name('.rodata')
    pos = 0x45470 - strings['sh_addr']
    require(strings.data()[pos:].startswith(b'/system/etc/latency_first_lvpipe.json\0'), 'unexpected main graph')
    raw = (directory/'latency_first_lvpipe.json').read_bytes()
    require(sha256(raw) == 'eb8f5b5799ff9e7ca50e9984206672984b6f828d0d276156bfa301bf195c98f2', 'unexpected main graph hash')
    node = next(n for n in json.loads(raw)['Nodes'] if n['nodeId'] == 0)
    require(node['name'] == 'OMX.dji.video_reader.wlvdec', 'unexpected primary source')
    url = json.loads(node['parameter']['url'])
    require((url['input_fmt'],url['usb_interface']) == ('h265',3), 'unexpected primary source defaults')
    service_config = (directory/'dji_media_service.json').read_bytes()
    require(sha256(service_config) == '3fa1bf9798435190859ab2974575e8bd6ceb9094feaf8f4272b1c30ac38fe88d', 'unexpected media service config')
    require(json.loads(service_config)['modes']['liveview']['supportable'] is True, 'liveview mode not advertised')
    server = images['dji_media_server']
    for address, op, operands in ((0x17ca8,'tbz','w0, #0, #0x17cb8'), (0x17cac,'mov','w1, #1'),
                                  (0x17cb4,'bl','#0x17fac'), (0x18284,'add','x3, sp, #0xa0'),
                                  (0x1828c,'bl','#0x19fd4'), (0x19ff4,'mov','x22, x3'),
                                  (0x1a074,'mov','x8, x0'), (0x1a07c,'mov','x0, x22'), (0x1a080,'blr','x8')):
        server.check_instruction(address,op,operands)
    mode.check_plt_call(0x15c28, '_ZN3dji16LiveviewWorkModeC2ERNSt3__110shared_ptrINS_16MsPublicResourceEEE')
    if inventory is not None:
        write_inventory(images, inventory)
    report = {'file_hashes': HASHES, 'graph': 'latency_first_lvpipe.json', 'source': node['name'],
            'default_codec': url['input_fmt'], 'decoded_port': node['parameter']['portDef'][0],
            'startup_factory': 'supportLiveview() -> mode 1 -> createWorkModeLiveview(shared_ptr<MsPublicResource>&)',
            'wlm_before_notify': 'in-band liveview SEI timing metadata update; USB skips this call',
            'codec_stream_callback': 'wl_codec_vdec_recv_api', 'compressed_submit': 'DecDecode(instance, stream_input)',
            'primary_input': {'port': url['wl_port_id'], 'interface': url['usb_interface'],
                              'configured_in': hex(url['usb_ep_in']), 'configured_out': hex(url['usb_ep_out']),
                              'transfer': 'libusb_bulk_transfer_ion', 'request_bytes': 0x100000},
            'same_session_legacy_media_transform_shown': False}
    if wlm_directory is not None:
        report['wlm_liveview1'] = verify_wlm(wlm_directory)
    if usb_library is not None:
        report['primary_input']['host_ion_ingress'] = verify_ion_ingress(usb_library, framework)
    return report


def write_inventory(images, path):
    server = images['dji_media_server']
    sites = server.branches_to([0x9968,0x9668,0x9678,0x9978,0x19fd4,0x17fac,0x17b20])
    listing = {}
    for binary, name in [('libwl_codec.so', 'wl_codec_vdec_recv'), ('libduml_vcodec.so', 'vdec_decode')]:
        image = images[binary]
        symbol, = image.symbols.get_symbol_by_name(name)
        address, size = symbol['st_value'], symbol['st_size']
        listing[name] = {'elf': binary, 'address': hex(address), 'symbol_bytes': size,
                         'instructions': image.listing(address, size)}
    plt = server.elf.get_section_by_name('.plt')
    stubs = {}
    for target in (0x9968,0x9668,0x9678,0x9978):
        off = target-plt['sh_addr']
        stubs[hex(target)] = {'import': server.plt_name(target),
                              'stub': [f'{i.mnemonic} {i.op_str}' for i in server.code.disasm(plt.data()[off:off+16], target)],
                              'direct_b_bl_sites': [hex(a) for a in sites[target]],
                              'caller_windows': {hex(a): server.listing(a-24,28) for a in sites[target]}}
    names = {'wl_codec_vdec_recv','wl_codec_vdec_recv_api','vdec_decode','duss_wl_recv','duss_hal_vdec_decstrm'}
    incoming = []
    pointer_refs = {}
    for binary, image in images.items():
        pointer_refs[binary] = {hex(addr): name for addr,name in image.relocations.items() if name in names}
        targets = {image.plt_base+16*i: name for i,name in enumerate(image.imports) if name in names}
        for name in names:
            for symbol in image.symbols.get_symbol_by_name(name) or []:
                if symbol['st_shndx'] != 'SHN_UNDEF':
                    targets[symbol['st_value']] = name
        for target, callers in image.branches_to(targets).items():
            if callers:
                incoming.append({'elf': binary, 'direct_target': hex(target), 'name': targets[target],
                                 'callers': {hex(a): image.listing(a-24,28) for a in callers}})
    indirect = {
        'omx_buffer_submit': images['libOmxWlVdecSource.so'].listing(0x9f44,0x28),
        'omx_requeue': images['libOmxWlVdecSource.so'].listing(0xa18c,0x28),
        'channel_ops_dispatch': images['libduml_frwk.so'].listing(0xd7fb8,0x1c),
        'stream_callback_binding': images['libduml_frwk.so'].listing(0x100914,0x18),
        'stream_worker_dispatch': images['libduml_frwk.so'].listing(0x104d8c,0x10),
        'hal_ops_binding': images['libduml_vcodec.so'].listing(0x37918,0x1c),
        'hal_ops_dispatch': images['libduml_vcodec.so'].listing(0x74e0,0x10),
    }
    report = {'functions': listing, 'server_stubs': stubs, 'symbol_relocations': pointer_refs,
              'direct_codec_and_wrapper_references': incoming, 'resolved_indirect_paths': indirect,
              'server_local_direct_callers': {hex(a): list(map(hex,sites[a])) for a in (0x19fd4,0x17fac,0x17b20)},
              'loader': server.listing(0x19fd4, 0x298), 'liveview_select': server.listing(0x17ca0,0x18),
              'plugin_factory': images['libWorkModeLiveview.so'].listing(0x15c08,0x34)}
    path.write_text(json.dumps(report, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='local directory with the pinned G3 ELFs and main graph JSON')
    parser.add_argument('--inventory', type=Path, help='write full decoder listings and local B/BL caller inventories')
    parser.add_argument('--wlm-directory', type=Path, help='verify the separate stock WLM receiver and profile')
    parser.add_argument('--usb-library', type=Path, help='verify the fw1600 host ION submission and completion')
    args = parser.parse_args()
    print(json.dumps(verify(args.directory, args.inventory, args.wlm_directory, args.usb_library), indent=2))
