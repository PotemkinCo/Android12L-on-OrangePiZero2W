#!/usr/bin/env python3
"""Package a disk-free boot overlay; never read or modify data/android-arm64.img."""
import gzip
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parent.parent
os.chdir(ROOT)
target = ROOT / 'prepared/android/arm64'
manifest_path = target / 'userspace-manifest.json'
manifest = json.loads(manifest_path.read_text())
if manifest.get('usb_gadget') != 'ncm':
    raise ValueError('Refusing to package a non-NCM payload')
# Validate the generated text AND legacy U-Boot script, not metadata alone.
import struct
import zlib
text = (target / 'boot-android-usb.txt').read_bytes()
script = (target / 'boot-android-usb.scr').read_bytes()
header = list(struct.unpack('>7I4B32s', script[:64]))
header_crc = header[1]
header[1] = 0
if (header[0] != 0x27051956 or zlib.crc32(struct.pack('>7I4B32s', *header)) != header_crc
        or header[3] != len(script) - 64 or zlib.crc32(script[64:]) != header[6]
        or script[64:72] != struct.pack('>II', len(text), 0) or script[72:] != text):
    raise ValueError('Generated U-Boot script length/CRC/text mismatch')
params = text.decode().splitlines()[0].split()
expected = ['g_ncm.idVendor=0x1f3a', 'g_ncm.idProduct=0xefeb',
            'g_ncm.iProduct=OrangePi-Android-USB-NCM',
            'g_ncm.dev_addr=02:1f:3a:00:00:02', 'g_ncm.host_addr=02:1f:3a:00:00:01',
            'rdinit=/opi-init', 'opi_recovery', 'nbd.boot_platform=1']
if any(params.count(value) != 1 for value in expected) or any(p.startswith('g_ether.') for p in params):
    raise ValueError('Invalid generated NCM boot arguments')
abi = json.loads((target / 'ncm-module-abi.json').read_text())
if not abi['unchanged_disk_modules_compatible']:
    raise ValueError('Baseline disk compatibility was not checked')
manifest.update(baseline_release='v0.1.0', disk_image_modified=False,
                build_commit=os.environ.get('GITHUB_SHA', subprocess.check_output(
                    ['git', 'rev-parse', 'HEAD'], text=True).strip()),
                github_run_id=os.environ.get('GITHUB_RUN_ID'),
                hardware_validation='pending: macOS AppleUserNCM and Linux cdc_ncm',
                source_patches={p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
                                for p in ['src/kernel.patch', 'src/kernel-ncm.patch']})
extra = ['prepared/android/arm64/ncm-module-abi.json',
         'prepared/android/arm64/kernel-usbnet-clang12-build/build-receipt.json',
         'prepared/android/arm64/confirm-android-control.sh',
         'prepared/android/arm64/confirm-android-ready.sh',
         'prepared/android/arm64/disk-layout.json']
for name in extra:
    manifest['files'][name] = hashlib.sha256(Path(name).read_bytes()).hexdigest()
for name, expected in manifest['files'].items():
    if hashlib.sha256(Path(name).read_bytes()).hexdigest() != expected:
        raise ValueError('Manifest mismatch: ' + name)
manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
stage = ROOT / 'build/android12l-macos-ncm-boot'
if stage.exists():
    shutil.rmtree(stage)
stage.mkdir()
tracked = subprocess.check_output(['git', 'ls-files', 'tools', 'src', 'licenses'], text=True).splitlines()
paths = sorted(set(list(manifest['files']) + tracked + [
    'prepared/android/arm64/userspace-manifest.json',
    'prepared/android/arm64/boot-android-usb.txt', 'docs/macos-ncm.md', 'LICENSE', 'NOTICE.md']))
for name in paths:
    source = Path(name)
    if not source.is_file() or source.is_symlink():
        raise ValueError('Expected regular tracked payload file: ' + name)
    dest = stage / name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)
    dest.chmod(0o755 if os.access(source, os.X_OK) else 0o644)
(stage / 'SHA256SUMS').write_text(''.join(
    hashlib.sha256((stage / name).read_bytes()).hexdigest() + '  ' + name + '\n'
    for name in paths))
subprocess.run(['sha256sum', '-c', 'SHA256SUMS'], cwd=stage, check=True, stdout=subprocess.DEVNULL)
dist = ROOT / 'dist'
dist.mkdir(exist_ok=True)
output = dist / 'android12l-macos-ncm-boot.tar.gz'
with output.open('wb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as gz:
    with tarfile.open(fileobj=gz, mode='w|') as archive:
        for path in sorted(stage.rglob('*')):
            info = archive.gettarinfo(str(path), arcname=str(Path(stage.name) / path.relative_to(stage)))
            info.uid = info.gid = 0
            info.uname = info.gname = ''
            info.mtime = 0
            if path.is_file():
                with path.open('rb') as stream:
                    archive.addfile(info, stream)
            else:
                archive.addfile(info)
shutil.copyfile(manifest_path, dist / 'userspace-manifest.json')
(dist / 'SHA256SUMS').write_text(''.join(
    hashlib.sha256((dist / name).read_bytes()).hexdigest() + '  ' + name + '\n'
    for name in [output.name, 'userspace-manifest.json']))
print('Packaged verified NCM boot overlay; existing disk and ECM release untouched')
