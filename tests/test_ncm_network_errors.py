import contextlib
import errno
import importlib.util
import io
from pathlib import Path
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('disk_server', Path(__file__).resolve().parents[1] / 'tools/serve-usb-disk.py')
server = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server)


class NetworkErrors(unittest.TestCase):
    def test_missing_dhcp_is_reported_and_retried_with_source_binding(self):
        connected = object()
        log = io.StringIO()
        with patch.object(server.socket, 'create_connection', side_effect=[
                OSError(errno.EADDRNOTAVAIL, 'Cannot assign requested address'), connected]) as connect, \
                patch.object(server.time, 'sleep'), contextlib.redirect_stderr(log):
            self.assertIs(server.connect('192.168.246.2', 5555, 10, '192.168.246.1'), connected)
            self.assertEqual(connect.call_args.kwargs['source_address'], ('192.168.246.1', 0))
        self.assertIn('Cannot assign requested address', log.getvalue())

    def test_permission_error_is_fatal_and_reported(self):
        log = io.StringIO()
        with patch.object(server.socket, 'create_connection', side_effect=OSError(errno.EACCES, 'denied')) as connect, \
                contextlib.redirect_stderr(log):
            with self.assertRaises(OSError):
                server.connect('192.168.246.2', 5555, 10, '192.168.246.1')
        self.assertEqual(connect.call_count, 1)
        self.assertIn('denied', log.getvalue())
