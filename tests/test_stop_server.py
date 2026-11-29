import fcntl
import importlib.util
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('stopper', Path(__file__).resolve().parents[1] / 'tools/stop-android-usb.py')
stopper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stopper)


class StopServerTests(unittest.TestCase):
    def test_detached_server_ignoring_sigint_releases_lock_on_sigterm(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'tools').mkdir()
            disk = root / 'disk.img'
            disk.write_bytes(bytes(512))
            script = root / 'tools/serve-usb-disk.py'
            script.write_text('import fcntl,signal,time,sys\n'
                              'signal.signal(signal.SIGINT,signal.SIG_IGN)\n'
                              'f=open(sys.argv[1],"r+b")\nfcntl.flock(f,fcntl.LOCK_EX)\n'
                              'print("locked",flush=True)\ntime.sleep(30)\n')
            token = 'a' * 32
            child = subprocess.Popen([sys.executable, str(script), str(disk), '--instance-token', token],
                                     stdout=subprocess.PIPE, text=True, start_new_session=True)
            try:
                self.assertEqual(child.stdout.readline().strip(), 'locked')
                with disk.open('rb') as handle:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    with patch.object(stopper, 'ROOT', root):
                        stopper.release_owned_server(dict(pid=child.pid, instance_token=token))
                    self.assertEqual(child.wait(timeout=5), -signal.SIGTERM)
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=5)
                child.stdout.close()

    def test_mismatched_owner_is_never_signalled(self):
        with patch.object(stopper.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, 'unrelated command')), \
                patch.object(stopper.os, 'kill') as kill:
            with self.assertRaisesRegex(RuntimeError, 'no longer matches'):
                stopper.release_owned_server(dict(pid=12345, instance_token='b' * 32))
            kill.assert_not_called()
