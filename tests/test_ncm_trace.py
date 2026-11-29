import struct
import sys
from pathlib import Path
import unittest
import zlib
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from ncm_trace import MAGIC, SIZE, decode


def trace(sequences):
    data = bytearray(SIZE)
    data[:8] = MAGIC
    struct.pack_into('<4I', data, 8, 1, 256, 255, max(sequences, default=0))
    for sequence in sequences:
        text = f'notification {sequence}'.encode()
        offset = 64 + ((sequence - 1) % 255) * 256
        struct.pack_into('<QQII', data, offset, sequence, sequence * 1000, len(text), zlib.crc32(struct.pack('<QI', sequence * 1000, len(text)) + text))
        data[offset + 24:offset + 24 + len(text)] = text
    return data


class TraceTests(unittest.TestCase):
    def test_wrapped_ring_is_ordered(self):
        result = decode(trace(range(1, 301)))
        self.assertEqual([row['sequence'] for row in result['records']], list(range(46, 301)))
        self.assertEqual(result['rejected_records'], 0)

    def test_torn_payload_rejected(self):
        data = trace([1, 2])
        data[64 + 24] ^= 1
        result = decode(data)
        self.assertEqual(result['rejected_records'], 1)
        self.assertEqual([row['sequence'] for row in result['records']], [2])

    def test_torn_commit_and_bad_geometry(self):
        data = trace([1])
        struct.pack_into('<Q', data, 64, 999)
        self.assertEqual(decode(data)['rejected_records'], 1)
        struct.pack_into('<I', data, 12, 1)
        with self.assertRaises(ValueError):
            decode(data)

    def test_no_retention_not_reported_as_success(self):
        with self.assertRaisesRegex(ValueError, 'No retained'):
            decode(bytes(SIZE))


class DescriptorTests(unittest.TestCase):
    @staticmethod
    def descriptor(packet_size=16):
        body = (bytes([9,4,0,0,1,2,13,0,0]) + bytes([7,5,0x84,3,packet_size,0,9]) +
                bytes([9,4,1,0,0,10,0,1,0]) + bytes([9,4,1,1,2,10,0,1,0]) +
                bytes([7,5,0x81,2,0,2,0]) + bytes([7,5,0x01,2,0,2,0]))
        return bytes([9,2,len(body)+9,0,2,1,0,0xc0,1]) + body

    def test_control_data_alts_and_notification_endpoint(self):
        from ncm_trace import configuration
        self.assertTrue(configuration(self.descriptor())['ncm_shape_valid'])
        self.assertFalse(configuration(self.descriptor(8))['ncm_shape_valid'])

    def test_truncated_config_rejected(self):
        from ncm_trace import configuration
        with self.assertRaises(ValueError):
            configuration(self.descriptor()[:-1])
