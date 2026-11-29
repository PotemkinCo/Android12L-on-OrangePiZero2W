"""Validate the generated boot text and legacy U-Boot script before packaging."""
import struct
import zlib


def validate(text, script):
    if len(script) < 72:
        raise ValueError('Truncated U-Boot script')
    header = list(struct.unpack('>7I4B32s', script[:64]))
    header_crc = header[1]
    header[1] = 0
    if (header[0] != 0x27051956 or zlib.crc32(struct.pack('>7I4B32s', *header)) != header_crc
            or header[3] != len(script) - 64 or zlib.crc32(script[64:]) != header[6]
            or script[64:72] != struct.pack('>II', len(text), 0) or script[72:] != text):
        raise ValueError('Generated U-Boot script length/CRC/text mismatch')
    lines = text.decode().splitlines()
    if not lines or not lines[0].startswith('setenv bootargs ') or sum(
            line.startswith('setenv bootargs ') for line in lines) != 1:
        raise ValueError('Expected exactly one bootargs command')
    params = lines[0].split()[2:]
    expected = ['g_ncm.idVendor=0x1f3a', 'g_ncm.idProduct=0xefeb',
                'g_ncm.iProduct=OrangePi-Android-USB-NCM',
                'g_ncm.dev_addr=02:1f:3a:00:00:02', 'g_ncm.host_addr=02:1f:3a:00:00:01',
                'rdinit=/opi-init', 'opi_recovery', 'nbd.boot_platform=1']
    for value in expected:
        key = value.split('=')[0]
        matching = [p for p in params if p.split('=')[0] == key]
        if matching != [value]:
            raise ValueError('Invalid/duplicate NCM boot argument: ' + key)
    if any(p.startswith('g_ether.') for p in params):
        raise ValueError('NCM boot script includes ECM parameters')
