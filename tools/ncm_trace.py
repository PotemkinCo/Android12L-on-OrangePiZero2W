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
        if (length > 231 or zlib.crc32(struct.pack('<QI', ns, length) + payload) != crc or
                not max(1, next_sequence - slots + 1) <= sequence <= next_sequence or
                (sequence - 1) % slots != slot):
            rejected += 1
            continue
        records.append(dict(sequence=sequence, monotonic_ns=ns,
                            event=payload.decode('utf-8', errors='replace')))
    return dict(version=version, next_sequence=next_sequence, rejected_records=rejected,
                records=sorted(records, key=lambda row: row['sequence']))


def configuration(data):
    """Summarize the host-read configuration without issuing SET requests."""
    if len(data) < 9 or data[1] != 2 or int.from_bytes(data[2:4], 'little') != len(data):
        raise ValueError('Truncated/invalid configuration descriptor')
    interfaces, current, offset = [], None, 0
    while offset < len(data):
        length, kind = data[offset:offset + 2]
        if length < 2 or offset + length > len(data):
            raise ValueError('Invalid descriptor boundary')
        raw = data[offset:offset + length]
        if kind == 4:
            if length < 9:
                raise ValueError('Short interface descriptor')
            current = dict(number=raw[2], alt=raw[3], endpoint_count=raw[4],
                           usb_class=raw[5], subclass=raw[6], protocol=raw[7], endpoints=[])
            interfaces.append(current)
        elif kind == 5 and current is not None:
            if length < 7:
                raise ValueError('Short endpoint descriptor')
            current['endpoints'].append(dict(address=raw[2], attributes=raw[3],
                                             maxpacket=int.from_bytes(raw[4:6], 'little') & 0x7FF,
                                             interval=raw[6]))
        offset += length
    control = [i for i in interfaces if (i['usb_class'], i['subclass'], i['alt']) == (2, 13, 0)]
    data_alts = [i for i in interfaces if (i['usb_class'], i['subclass'], i['protocol']) == (10, 0, 1)]
    notify = [e for i in control for e in i['endpoints']
              if e['address'] & 0x80 and e['attributes'] & 3 == 3]
    return dict(interfaces=interfaces, ncm_shape_valid=(
        len(control) == 1 and len(notify) == 1 and notify[0]['maxpacket'] >= 16 and
        notify[0]['interval'] > 0 and
        any(i['alt'] == 0 and i['endpoint_count'] == 0 for i in data_alts) and
        any(i['alt'] == 1 and i['endpoint_count'] == 2 for i in data_alts)))
