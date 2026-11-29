import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('reader', Path(__file__).resolve().parents[1] / 'tools/read-ncm-trace.py')
reader = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reader)


class BackendTests(unittest.TestCase):
    def test_native_helper_does_not_need_dynamic_libusb_discovery(self):
        with tempfile.TemporaryDirectory() as directory:
            helper = Path(directory) / 'ncm-ep0'
            helper.write_text('#!/usr/bin/env python3\nprint(\'{"backend":"native-test","device_access":false}\')\n')
            helper.chmod(0o755)
            with patch.dict(os.environ, {'OPI_NCM_EP0': str(helper)}, clear=True), \
                    patch.object(reader.ctypes.util, 'find_library', side_effect=AssertionError('must not search')):
                self.assertEqual(reader.backend_probe()['backend'], 'native-test')

    def test_missing_backend_is_explicit(self):
        with patch.object(reader, 'native_helper', return_value=None), \
                patch.dict(os.environ, {}, clear=True), patch.object(reader.ctypes.util, 'find_library', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'No packaged native EP0 helper'):
                reader.backend_probe()

    def test_permissions_do_not_trigger_driver_detachment_or_fallback(self):
        import subprocess
        with patch.object(reader, 'native_helper', return_value=Path('/test/ncm-ep0')), \
                patch.object(reader.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'LIBUSB_ERROR_ACCESS; no driver detached')), \
                patch.object(reader, 'read_usb_dynamic', side_effect=AssertionError('no fallback')):
            with self.assertRaisesRegex(RuntimeError, 'LIBUSB_ERROR_ACCESS'):
                reader.read_usb()
