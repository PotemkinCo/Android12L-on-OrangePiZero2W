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
