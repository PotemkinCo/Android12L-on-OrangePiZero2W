#!/usr/bin/env python3
"""Fail closed unless every unchanged v0.1.0 disk module matches this kernel."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent.parent
image = ROOT / 'prepared/android/arm64/modified/vendor_dlkm_usbnet_a.img'
symvers = ROOT / 'build/android-kernel-usbnet-out/Module.symvers'
versions = {row.split()[1]: int(row.split()[0], 16)
            for row in symvers.read_text().splitlines()}

def run(*args):
    return subprocess.check_output(args, text=True, stderr=subprocess.PIPE)

listing = run('debugfs', '-R', 'ls -p /lib/modules', str(image))
names = [p[5] for row in listing.splitlines() if len(p := row.split('/')) > 5
         and p[5].endswith('.ko')]
if not names or any(not re.fullmatch(r'[A-Za-z0-9_.-]+\.ko', n) for n in names):
    raise ValueError('Missing or invalid baseline modules')
with tempfile.TemporaryDirectory() as temp:
    modules = []
    for name in names:
        path = Path(temp) / name
        run('debugfs', '-R', f'dump /lib/modules/{name} {path}', str(image))
        if '5.4.125 ' not in run('modinfo', '-F', 'vermagic', str(path)):
            raise ValueError('Unexpected module vermagic: ' + name)
        modules.append(path)
        exports = subprocess.run(['modprobe', '--show-exports', str(path)],
                                 capture_output=True, text=True)
        if exports.returncode:
            # kmod 29 reports ENOENT, newer kmod ENODATA for no exports.
            # Prove absence using ELF symbols rather than matching errno text.
            symbols = run('readelf', '-sW', str(path))
            if re.search(r'\b__ksymtab_\w+', symbols):
                raise RuntimeError(exports.stderr)
            if exports.stdout.strip():
                raise ValueError('Partial module export listing: ' + name)
        for row in exports.stdout.splitlines():
            crc, symbol = row.split()
            if symbol in versions and versions[symbol] != int(crc, 16):
                raise ValueError('Conflicting export: ' + symbol)
            versions[symbol] = int(crc, 16)
    checked = 0
    for path in modules:
        imports = run('modprobe', '--dump-modversions', str(path)).splitlines()
        if not imports:
            raise ValueError('No versioned imports: ' + path.name)
        for row in imports:
            crc, symbol = row.split()
            if versions.get(symbol) != int(crc, 16):
                raise ValueError(f'Incompatible disk module {path.name}: {symbol}')
            checked += 1
receipt = dict(unchanged_disk_modules_compatible=True, modules=sorted(names),
               imported_symbols_checked=checked,
               vendor_dlkm_sha256=hashlib.sha256(image.read_bytes()).hexdigest(),
               scope='symbol CRC/vermagic checks; runtime hardware validation pending')
(ROOT / 'prepared/android/arm64/ncm-module-abi.json').write_text(json.dumps(receipt, indent=2) + '\n')
print(json.dumps(receipt, indent=2))
