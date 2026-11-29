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
from ncm_boot import validate as validate_ncm_boot
validate_ncm_boot((target / 'boot-android-usb.txt').read_bytes(),
                  (target / 'boot-android-usb.scr').read_bytes())
dtb = str(target / 'vendor-android-usb.dtb')
node = '/reserved-memory/usb-flight@4f910000'
if subprocess.check_output(['fdtget', '-t', 'x', dtb, node, 'reg'], text=True).split() != ['0', '4f910000', '0', '10000']:
    raise ValueError('NCM flight recorder RAM reservation is absent or incorrect')
subprocess.run(['fdtget', dtb, node, 'no-map'], check=True, stdout=subprocess.DEVNULL)
abi = json.loads((target / 'ncm-module-abi.json').read_text())
if not abi['unchanged_disk_modules_compatible']:
    raise ValueError('Baseline disk compatibility was not checked')
native = sorted(str(p.relative_to(ROOT)) for p in (ROOT / 'tools/native').rglob('*') if p.is_file())
for host in ['Linux-x86_64', 'Darwin-arm64', 'Darwin-x86_64']:
    for program in ['ncm-ep0', 'sunxi-fel', 'catch-fel', 'read-spi-usb']:
        if not (ROOT / 'tools/native' / host / program).is_file():
            raise ValueError('Missing native host tool: ' + host + '/' + program)
receipt = json.loads((target / 'kernel-usbnet-clang12-build/build-receipt.json').read_text())
compiled_notify = receipt.get('notification_descriptors')
if not compiled_notify or any(v['maxpacket'] != 32 for v in compiled_notify.values()):
    raise ValueError('Compiled NCM short-packet notification descriptors were not verified')
manifest['ncm_notification_descriptors'] = compiled_notify
manifest['ncm_notification_framing'] = '32-byte endpoint; 16-byte SPEED_CHANGE and 8-byte CONNECTION are short packets; hardware acceptance pending'
manifest.update(baseline_release='v0.1.0', disk_image_modified=False,
                build_commit=os.environ.get('GITHUB_SHA', subprocess.check_output(
                    ['git', 'rev-parse', 'HEAD'], text=True).strip()),
                github_run_id=os.environ.get('GITHUB_RUN_ID'),
                hardware_validation='pending: macOS AppleUSBNCMControl/AppleUSBNCMData and Linux cdc_ncm',
                source_patches={p: hashlib.sha256(Path(p).read_bytes()).hexdigest()
                                for p in ['src/kernel.patch', 'src/kernel-ncm.patch']})
extra = [n for n in native if Path(n).name in {'ncm-ep0', 'sunxi-fel', 'catch-fel', 'read-spi-usb'}] + ['prepared/android/arm64/ncm-module-abi.json',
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
paths = sorted(set(list(manifest['files']) + tracked + native + [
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
