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


def configuration(data, speed=None):
    """Summarize the host-read configuration without issuing SET requests."""
    if len(data) < 9 or data[1] != 2 or int.from_bytes(data[2:4], 'little') != len(data):
        raise ValueError('Truncated/invalid configuration descriptor')
    interfaces, current, offset = [], None, 0
    functionals = []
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
        elif kind == 0x24 and length >= 6 and raw[2] == 0x1A:
            functionals.append(dict(version=int.from_bytes(raw[3:5], 'little'), capabilities=raw[5],
                                    extended_ntb_input_size_supported=bool(raw[5] & 0x20)))
        offset += length
    control = [i for i in interfaces if (i['usb_class'], i['subclass'], i['alt']) == (2, 13, 0)]
    data_alts = [i for i in interfaces if (i['usb_class'], i['subclass'], i['protocol']) == (10, 0, 1)]
    notify = [e for i in control for e in i['endpoints']
              if e['address'] & 0x80 and e['attributes'] & 3 == 3]
    return dict(interfaces=interfaces, ncm_functional_descriptors=functionals, usb_speed=speed, ncm_shape_valid=(
        len(control) == 1 and len(notify) == 1 and notify[0]['maxpacket'] >= 16 and
        notify[0]['interval'] > 0 and (speed not in (3, 4, 5) or notify[0]['interval'] <= 16) and
        any(i['alt'] == 0 and i['endpoint_count'] == 0 and not i['endpoints'] for i in data_alts) and
        any(i['alt'] == 1 and i['endpoint_count'] == len(i['endpoints']) == 2 and
            {e['address'] & 0x80 for e in i['endpoints']} == {0, 0x80} and
            all(e['attributes'] & 3 == 2 and e['maxpacket'] > 0 for e in i['endpoints']) for i in data_alts)))


REQUEST_NAMES = {0x80: 'GET_NTB_PARAMETERS', 0x84: 'SET_NTB_FORMAT',
                 0x86: 'SET_NTB_INPUT_SIZE', 0x8A: 'SET_CRC_MODE',
                 0x43: 'SET_ETHERNET_PACKET_FILTER'}


def negotiation(trace):
    """Presence in valid records is evidence; absence is never proof of no request."""
    import re
    requests = {name: [] for name in REQUEST_NAMES.values()}
    for row in trace['records']:
        match = re.search(r'ncm setup type=([0-9a-f]+) req=([0-9a-f]+) value=(\d+) index=(\d+) len=(\d+)', row['event'])
        if not match:
            continue
        kind, request, value, index, length = match.groups()
        name = REQUEST_NAMES.get(int(request, 16))
        if name:
            requests[name].append(dict(sequence=row['sequence'], monotonic_ns=row['monotonic_ns'],
                                       request_type=int(kind, 16), value=int(value),
                                       interface=int(index), length=int(length)))
    sequences = [r['sequence'] for r in trace['records']]
    incomplete = (trace['rejected_records'] > 0 or not sequences or sequences[0] != 1 or
                  len(sequences) != trace['next_sequence'])
    return dict(requests=requests, record_stream_incomplete=incomplete,
                set_ntb_input_size_observed=bool(requests['SET_NTB_INPUT_SIZE']),
                set_ntb_input_size_absence_is_proof=False,
                kernel_reset_default_ntb_input_size=16384,
                current_ntb_input_size_verified=False,
                interpretation=('SET_NTB_INPUT_SIZE is present in valid records' if requests['SET_NTB_INPUT_SIZE'] else
                                'Not present in valid records; cannot distinguish host default-size use, an incomplete negotiation, or lost records'))


def notification(data):
    """Decode a complete CDC notification, including speed payload and interface."""
    if len(data) < 8:
        raise ValueError('Short CDC notification')
    kind, code, value, index, length = struct.unpack_from('<BBHHH', data)
    if kind != 0xA1 or len(data) != 8 + length:
        raise ValueError('Invalid CDC notification header or transfer length')
    if code == 0x2A and length == 8:
        down, up = struct.unpack_from('<II', data, 8)
        return dict(type='SPEED_CHANGE', interface=index, downstream_bps=down, upstream_bps=up,
                    nonzero_speed=down > 0 and up > 0)
    if code == 0 and length == 0 and value in (0, 1):
        return dict(type='NETWORK_CONNECTION', interface=index, connected=bool(value))
    raise ValueError('Unsupported/malformed CDC notification')


def correlate(trace, host_events):
    """Match supplied host capture bytes to device completions without inferring receipt.

    Acquisition provenance belongs to the external capture. No device log can be
    promoted to host evidence, and repeated equal payloads stay ambiguous.
    """
    import re
    if not isinstance(host_events, list) or any(not isinstance(e, dict) for e in host_events):
        raise ValueError('Host USB events must be a JSON array of transfer records')
    result = []
    device = []
    for record in trace['records']:
        match = re.search(r'notify complete .*status=0 actual=(\d+) length=(\d+) bytes=([0-9a-f]+)', record['event'])
        if match:
            actual, length, raw = match.groups()
            if int(actual) == int(length) == len(raw) // 2:
                device.append((record, raw))
    for event in host_events:
        if (event.get('source') != 'host-usb-capture' or event.get('vid') != 0x1F3A or
                event.get('pid') != 0xEFEB or event.get('endpoint') != 0x84 or
                event.get('direction') != 'in' or event.get('status') != 0 or
                not isinstance(event.get('host_utc_ns'), int) or event['host_utc_ns'] <= 0):
            raise ValueError('Host event must identify a successful timestamped efeb interrupt-IN transfer on endpoint 0x84')
        raw = event.get('payload_hex', '')
        if not isinstance(raw, str):
            raise ValueError('Host payload_hex must be a hexadecimal string')
        payload = bytes.fromhex(raw)
        if event.get('actual_length') != len(payload):
            raise ValueError('Host actual_length does not match captured bytes')
        parsed = notification(payload)
        matches = []
        for record, value in device:
            if value.lower() != raw.lower():
                continue
            submissions = [r for r in trace['records'] if r['sequence'] < record['sequence'] and
                           'notify submit ' in r['event'] and ('bytes=' + raw.lower()) in r['event'].lower()]
            submit = submissions[-1]['sequence'] if submissions else 0
            fifo = [r for r in trace['records'] if submit < r['sequence'] < record['sequence'] and
                    'int fifo consumed ep=84' in r['event']]
            matches.append(dict(sequence=record['sequence'], device_monotonic_ns=record['monotonic_ns'],
                                submission_sequence=submit or None,
                                fifo_consumed_records=[dict(sequence=r['sequence'], device_monotonic_ns=r['monotonic_ns']) for r in fifo]))
        result.append(dict(host_utc_ns=event['host_utc_ns'], notification=parsed,
                           device_completion_matches=matches, ambiguous=len(matches) != 1,
                           clock_domains_aligned=False))
    return dict(supplied_host_interrupt_events=result, acquisition_provenance='external capture supplied by operator',
                device_completion_alone_proves_host_receipt=False,
                hardware_acceptance_verified=False)
