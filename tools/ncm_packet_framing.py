"""Inspect notification descriptors embedded in the actual staged ARM64 Image."""
import struct


def descriptors(image, symbols):
    result = {}
    for speed, interval in [('fs', 32), ('hs', 9), ('ss', 9)]:
        symbol = speed + '_ncm_notify_desc'
        offset = symbols[symbol] - symbols['_text']
        if offset < 0 or offset + 7 > len(image):
            raise ValueError('Notification descriptor outside kernel Image: ' + symbol)
        length, kind, address, attributes, packet, poll = struct.unpack_from('<BBBBHB', image, offset)
        if (length, kind, address, attributes, packet, poll) != (7, 5, 0x80, 3, 32, interval):
            raise ValueError('Unexpected compiled notification descriptor: ' + symbol)
        result[speed] = dict(maxpacket=packet, interval=poll, bytes=image[offset:offset + 7].hex())
    offset = symbols['ss_ncm_notify_comp_desc'] - symbols['_text']
    if offset < 0 or offset + 6 > len(image):
        raise ValueError('SuperSpeed notification companion outside kernel Image')
    if struct.unpack_from('<BBBBH', image, offset) != (6, 0x30, 0, 0, 32):
        raise ValueError('Inconsistent SuperSpeed notification bytes per interval')
    return result


def completed_transfers(packet_lengths, maxpacket, host_read_length):
    """USB 2.0 5.7.3 completion model; this does not emulate a macOS driver.

    A transfer completes at the requested byte count or a short packet. The
    model deliberately keeps packet ACKs separate from host IRP completions.
    """
    completed, pending = [], 0
    for length in packet_lengths:
        if not 0 <= length <= maxpacket:
            raise ValueError('Packet exceeds endpoint maximum')
        if pending + length > host_read_length:
            raise ValueError('Host read buffer would overflow')
        pending += length
        if length < maxpacket or pending == host_read_length:
            completed.append(pending)
            pending = 0
    return completed, pending
