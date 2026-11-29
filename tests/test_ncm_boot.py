import struct
import sys
import zlib
from pathlib import Path
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from ncm_boot import validate

ARGS = ('setenv bootargs g_ncm.idVendor=0x1f3a g_ncm.idProduct=0xefeb '
        'g_ncm.iProduct=OrangePi-Android-USB-NCM g_ncm.dev_addr=02:1f:3a:00:00:02 '
        'g_ncm.host_addr=02:1f:3a:00:00:01 rdinit=/opi-init opi_recovery nbd.boot_platform=1')


def script(text):
    body = struct.pack('>II', len(text), 0) + text
    fields = [0x27051956, 0, 0, len(body), 0, 0, zlib.crc32(body), 5, 2, 6, 0, b'test']
    fields[1] = zlib.crc32(struct.pack('>7I4B32s', *fields))
    return struct.pack('>7I4B32s', *fields) + body


class BootTests(unittest.TestCase):
    def test_valid(self):
        text = (ARGS + '\n').encode()
        validate(text, script(text))

    def test_wrong_or_duplicate_pid_and_ecm(self):
        for text in [ARGS.replace('0xefeb', '0xefea'), ARGS + ' g_ncm.idProduct=0xefea',
                     ARGS + ' g_ether.idProduct=0xefea']:
            with self.assertRaises(ValueError):
                validate(text.encode(), script(text.encode()))

    def test_corrupt_or_stale_script(self):
        text = ARGS.encode()
        payload = bytearray(script(text))
        payload[-1] ^= 1
        for bad in [bytes(payload), script(text + b' changed'), b'bad']:
            with self.assertRaises(ValueError):
                validate(text, bad)
