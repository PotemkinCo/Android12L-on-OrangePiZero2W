import struct
import sys
from pathlib import Path
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from ncm_packet_framing import completed_transfers, descriptors


class FramingTests(unittest.TestCase):
    def test_16_byte_mps_can_merge_speed_and_connect(self):
        self.assertEqual(completed_transfers([16, 8], 16, 64), ([24], 0))
        self.assertEqual(completed_transfers([16, 8], 16, 16), ([16, 8], 0))

    def test_32_byte_mps_keeps_both_messages_short(self):
        for host_size in [16, 32, 64, 256]:
            self.assertEqual(completed_transfers([16, 8], 32, host_size), ([16, 8], 0))

    def test_compiled_descriptors_and_companion_must_agree(self):
        image = bytearray(128)
        symbols = {'_text': 0, 'fs_ncm_notify_desc': 8, 'hs_ncm_notify_desc': 24,
                   'ss_ncm_notify_desc': 40, 'ss_ncm_notify_comp_desc': 56}
        for name, interval in [('fs',32),('hs',9),('ss',9)]:
            struct.pack_into('<BBBBHB', image, symbols[name+'_ncm_notify_desc'], 7,5,0x80,3,32,interval)
        struct.pack_into('<BBBBH', image, 56, 6,0x30,0,0,32)
        self.assertEqual(descriptors(image, symbols)['hs']['maxpacket'],32)
        image[24+4]=16
        with self.assertRaises(ValueError):
            descriptors(image,symbols)
        image[24+4]=32
        image[56+4]=16
        with self.assertRaises(ValueError):
            descriptors(image,symbols)

    def test_no_silent_overflow(self):
        with self.assertRaises(ValueError):
            completed_transfers([16],32,8)
