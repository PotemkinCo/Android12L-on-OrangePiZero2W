"""Decode the fixed OPITRC1 flight recorder, rejecting torn/corrupt records."""
import struct
import zlib

BASE = 0x4F910000
SIZE = 0x10000
MAGIC = b'OPITRC1\0'


def decode(data):
    if len(data) != SIZE or data[:8] != MAGIC:
        raise ValueError('No retained OPITRC1 trace; DRAM retention/initialization is not established')
    version, stride, slots, next_sequence = struct.unpack_from('<4I', data, 8)
    if (version, stride, slots) != (1, 256, 255):
        raise ValueError('Unsupported trace geometry')
    records, rejected = [], 0
    for slot in range(slots):
        offset = 64 + slot * stride
        sequence, ns, length, crc = struct.unpack_from('<QQII', data, offset)
        if not sequence:
            continue
        payload = data[offset + 24:offset + 24 + min(length, 232)]
        if (length > 231 or zlib.crc32(payload) != crc or
                not max(1, next_sequence - slots + 1) <= sequence <= next_sequence or
                (sequence - 1) % slots != slot):
            rejected += 1
            continue
        records.append(dict(sequence=sequence, monotonic_ns=ns,
                            event=payload.decode('utf-8', errors='replace')))
    return dict(version=version, next_sequence=next_sequence, rejected_records=rejected,
                records=sorted(records, key=lambda row: row['sequence']))
