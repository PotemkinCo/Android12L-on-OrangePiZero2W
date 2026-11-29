import importlib.util
from pathlib import Path
import struct
import unittest
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
from ncm_trace import correlate, negotiation, notification, configuration

spec = importlib.util.spec_from_file_location('host_capture', Path(__file__).resolve().parents[1] / 'tools/capture-ncm-host.py')
host = importlib.util.module_from_spec(spec)
spec.loader.exec_module(host)


class CorrelationTests(unittest.TestCase):
    def test_rejected_records_preclude_claiming_request_absence(self):
        result = negotiation(dict(records=[dict(sequence=1, monotonic_ns=1,
                                                 event='ncm setup type=a1 req=80 value=0 index=0 len=28')],
                                  rejected_records=4, next_sequence=5))
        self.assertTrue(result['record_stream_incomplete'])
        self.assertFalse(result['set_ntb_input_size_observed'])
        self.assertFalse(result['set_ntb_input_size_absence_is_proof'])
        self.assertEqual(result['kernel_reset_default_ntb_input_size'], 16384)

    def test_seen_input_size_request_is_reported(self):
        result = negotiation(dict(records=[dict(sequence=1, monotonic_ns=1,
                                                 event='ncm setup type=21 req=86 value=0 index=0 len=4')],
                                  rejected_records=0, next_sequence=1))
        self.assertTrue(result['set_ntb_input_size_observed'])

    def test_host_bytes_match_device_completion_and_preceding_fifo_event(self):
        raw = struct.pack('<BBHHHII', 0xa1, 0x2a, 0, 0, 8, 425984000, 425984000).hex()
        trace = dict(records=[dict(sequence=i, monotonic_ns=i * 1000, event=e) for i, e in enumerate([
            'notify submit type=2a value=0 index=0 len=8 bytes=' + raw,
            'int fifo consumed ep=84',
            'notify complete state=2 status=0 actual=16 length=16 bytes=' + raw], 1)])
        event = dict(source='host-usb-capture', vid=0x1f3a, pid=0xefeb, endpoint=0x84,
                     direction='in', status=0, host_utc_ns=100000, actual_length=16, payload_hex=raw)
        result = correlate(trace, [event])
        match = result['supplied_host_interrupt_events'][0]
        self.assertTrue(match['notification']['nonzero_speed'])
        self.assertEqual(match['device_completion_matches'][0]['fifo_consumed_records'][0]['sequence'], 2)
        self.assertFalse(match['clock_domains_aligned'])
        self.assertFalse(result['hardware_acceptance_verified'])
        self.assertFalse(correlate(trace, [])['device_completion_alone_proves_host_receipt'])
        with self.assertRaises(ValueError):
            correlate(trace, [dict(event, source='device-log')])

    def test_connected_and_malformed_transfers(self):
        self.assertTrue(notification(struct.pack('<BBHHH', 0xa1, 0, 1, 0, 0))['connected'])
        with self.assertRaises(ValueError):
            notification(struct.pack('<BBHHH', 0xa1, 0x2a, 0, 0, 8))
        with self.assertRaises(ValueError):
            correlate(dict(records=[]), {})

    def test_passive_summary_preserves_link_and_medium(self):
        rows, names = host.summarize([{'IOLinkStatus': 1, 'IOLinkSpeed': 0,
                                       'IOActiveMedium': {'name': 'none'},
                                       'children': [{'BSD Name': 'en6'}, {'BSD Name': 'en1; unsafe'}]}])
        self.assertEqual(names, ['en6'])
        self.assertEqual(rows[0]['IOActiveMedium'], {'name': 'none'})
