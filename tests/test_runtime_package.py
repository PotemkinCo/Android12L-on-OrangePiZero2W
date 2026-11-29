import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location('runtime_package', Path(__file__).resolve().parents[1] / 'tools/package-usb-runtime.py')
runtime = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(runtime)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def archive(path, prefix, files, *, corrupt_sums=False):
    checksums = ''.join(f'{digest(data)}  {name}\n' for name, (data, _) in files.items()).encode()
    if corrupt_sums:
        checksums = checksums.replace(checksums[:64], b'0' * 64, 1)
    with tarfile.open(path, 'w:gz') as target:
        for name, (data, mode) in {**files, 'SHA256SUMS': (checksums, 0o600)}.items():
            member = tarfile.TarInfo(prefix + '/' + name)
            member.size, member.mode = len(data), mode
            target.addfile(member, io.BytesIO(data))


class RuntimePackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.baseline, self.overlay = self.root / 'baseline.tar.gz', self.root / 'overlay.tar.gz'
        self.output = self.root / 'out/android12l-usb-ncm.tar.gz'
        self.disk = b'pristine-public-disk' * 64
        self.original = {'data/android-arm64.img': (self.disk, 0o600), 'README.md': (b'old', 0o600)}
        self.files = {f'tools/native/{host}/{program}': (b'native fixture', 0o700)
                      for host in runtime.HOSTS for program in ['sunxi-fel', 'ncm-ep0', 'catch-fel', 'read-spi-usb']}
        self.files['prepared/android/arm64/userspace-manifest.json'] = (
            json.dumps({'usb_gadget': 'ncm', 'files': {'tools/native/Linux-x86_64/ncm-ep0': digest(b'native fixture')}}).encode(), 0o600)
        archive(self.baseline, 'android12l-usb-v0.1.0', self.original)
        self.write_overlay()

    def write_overlay(self):
        archive(self.overlay, 'android12l-macos-ncm-boot', self.files)

    def package(self, **kwargs):
        return runtime.package(self.baseline, self.overlay, self.output,
                               {'README.md': (b'current documentation', 0o600)},
                               baseline_sha=runtime.sha_file(self.baseline),
                               disk_sha=digest(self.disk), disk_size=len(self.disk), **kwargs)

    def test_complete_runtime_preserves_disk_and_verifies_every_file(self):
        manifest = self.package()
        self.assertEqual(manifest['host_platforms'], runtime.HOSTS)
        self.assertEqual(manifest['disk_image_sha256'], digest(self.disk))
        with tarfile.open(self.output) as result:
            files = {m.name.removeprefix('android12l-usb-ncm/'): result.extractfile(m).read()
                     for m in result if m.isfile()}
            self.assertTrue(all(m.uid == m.gid == 0 and not m.mode & 0o077 for m in result))
        self.assertEqual(files['data/android-arm64.img'], self.disk)
        self.assertEqual(files['README.md'], b'current documentation')
        checksums = runtime.sums(files.pop('SHA256SUMS'))
        self.assertEqual({n: digest(b) for n, b in files.items()}, checksums)
        outer = runtime.sums((self.output.parent / 'SHA256SUMS').read_bytes())
        self.assertEqual(outer[self.output.name], runtime.sha_file(self.output))

    def test_reject_unpinned_baseline(self):
        with self.assertRaisesRegex(ValueError, 'pinned pristine'):
            runtime.package(self.baseline, self.overlay, self.output, {})
        self.assertFalse(self.output.exists())

    def test_reject_missing_macos_uploader(self):
        del self.files['tools/native/Darwin-arm64/sunxi-fel']
        self.write_overlay()
        with self.assertRaisesRegex(ValueError, 'Missing executable'):
            self.package()

    def test_reject_corrupt_overlay(self):
        archive(self.overlay, 'android12l-macos-ncm-boot', self.files, corrupt_sums=True)
        with self.assertRaisesRegex(ValueError, 'Overlay checksums'):
            self.package()

    def test_reject_traversal_even_with_valid_checksums(self):
        self.files['../outside'] = (b'bad', 0o600)
        self.write_overlay()
        with self.assertRaisesRegex(ValueError, 'Unexpected archive path'):
            self.package()

    def test_reject_changed_disk_and_remove_partial_output(self):
        self.original['data/android-arm64.img'] = (b'x' * len(self.disk), 0o600)
        archive(self.baseline, 'android12l-usb-v0.1.0', self.original)
        with self.assertRaisesRegex(ValueError, 'Public disk checksum'):
            self.package()
        self.assertFalse(self.output.exists())
        self.assertFalse(self.output.with_suffix('.partial').exists())

    def test_reject_baseline_checksum_mismatch(self):
        archive(self.baseline, 'android12l-usb-v0.1.0', self.original, corrupt_sums=True)
        with self.assertRaisesRegex(ValueError, 'Baseline checksums'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_never_overwrite_existing_output(self):
        self.output.parent.mkdir()
        self.output.write_bytes(b'keep')
        with self.assertRaisesRegex(ValueError, 'already exists'):
            self.package()
        self.assertEqual(self.output.read_bytes(), b'keep')
