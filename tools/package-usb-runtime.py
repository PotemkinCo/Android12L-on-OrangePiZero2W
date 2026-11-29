#!/usr/bin/env python3
"""Combine only the pinned pristine public disk and verified NCM overlay in CI."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile

BASELINE_SHA = 'ebe0745d84086e083269fb5eb1d4bf2f57f12cfad8cbfb3a0841bb372df2a41f'
DISK_SHA = '7db1e965cf509afaecc6328f0457504a6fc1c4194f5f3778c7947c914f83e05a'
HOSTS = ['Linux-x86_64', 'Darwin-arm64', 'Darwin-x86_64']
ROOT = Path(__file__).resolve().parent.parent


def sha_file(path):
    with path.open('rb') as stream:
        digest = hashlib.sha256()
        while block := stream.read(8 * 1024**2):
            digest.update(block)
        return digest.hexdigest()


def name_in(member, prefix):
    path = PurePosixPath(member.name)
    if path.is_absolute() or '..' in path.parts or path.parts[0] != prefix:
        raise ValueError('Unexpected archive path: ' + member.name)
    if not (member.isfile() or member.isdir()):
        raise ValueError('Expected regular file/directory: ' + member.name)
    return str(path.relative_to(prefix))


def sums(data):
    result = {}
    for line in data.decode().splitlines():
        digest, name = line.split('  ', 1)
        if name in result or len(digest) != 64:
            raise ValueError('Invalid checksum entry: ' + name)
        result[name] = digest
    return result


def overlay_files(path):
    files = {}
    total = 0
    with tarfile.open(path, 'r|gz') as archive:
        for member in archive:
            name = name_in(member, 'android12l-macos-ncm-boot')
            if member.isdir():
                continue
            total += member.size
            if name in files or member.size > 64 * 1024**2 or total > 256 * 1024**2:
                raise ValueError('Oversized/duplicate overlay entry: ' + name)
            files[name] = (archive.extractfile(member).read(), member.mode)
    expected = sums(files.pop('SHA256SUMS')[0])
    actual = {n: hashlib.sha256(b).hexdigest() for n, (b, _) in files.items()}
    if actual != expected:
        raise ValueError('Overlay checksums/file set mismatch')
    return files


class HashedReader:
    def __init__(self, source):
        self.source = source
        self.digest = hashlib.sha256()

    def read(self, size=-1):
        data = self.source.read(size)
        self.digest.update(data)
        return data


def package(baseline, overlay, output, docs, *, baseline_sha=BASELINE_SHA,
            disk_sha=DISK_SHA, disk_size=8 * 1024**3):
    if sha_file(baseline) != baseline_sha:
        raise ValueError('Not the pinned pristine public baseline archive')
    if output.exists():
        raise ValueError('Output already exists')
    files = overlay_files(overlay)
    manifest_name = 'prepared/android/arm64/userspace-manifest.json'
    manifest = json.loads(files[manifest_name][0])
    if manifest.get('usb_gadget') != 'ncm':
        raise ValueError('Expected NCM manifest')
    for name, expected in manifest['files'].items():
        if hashlib.sha256(files[name][0]).hexdigest() != expected:
            raise ValueError('Overlay manifest mismatch: ' + name)
    for host in HOSTS:
        for program in ['sunxi-fel', 'ncm-ep0', 'catch-fel', 'read-spi-usb']:
            name = f'tools/native/{host}/{program}'
            if name not in files or not files[name][1] & 0o111:
                raise ValueError('Missing executable native tool: ' + name)
            manifest['files'][name] = hashlib.sha256(files[name][0]).hexdigest()
    manifest.update(runtime_package=True, host_platforms=HOSTS,
                    disk_image_sha256=disk_sha, disk_image_modified=False,
                    baseline_archive_sha256=baseline_sha)
    manifest_data = (json.dumps(manifest, indent=2) + '\n').encode()
    files[manifest_name] = (manifest_data, 0o600)
    files.update(docs)
    prefix = output.name.removesuffix('.tar.gz')
    actual, original = {}, {}
    expected = None
    directories = set()
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_suffix('.partial')
    try:
        with temporary.open('wb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0, compresslevel=6) as gz:
            with tarfile.open(fileobj=gz, mode='w|') as target:
                def add(name, size, mode, source):
                    full = PurePosixPath(prefix) / name
                    for parent in reversed(full.parents):
                        if str(parent) == '.' or str(parent) in directories:
                            continue
                        info = tarfile.TarInfo(str(parent))
                        info.type, info.mode = tarfile.DIRTYPE, 0o700
                        target.addfile(info)
                        directories.add(str(parent))
                    info = tarfile.TarInfo(str(full))
                    info.size, info.mode = size, 0o700 if mode & 0o111 else 0o600
                    reader = HashedReader(source)
                    target.addfile(info, reader)
                    actual[name] = reader.digest.hexdigest()
                    return actual[name]

                with tarfile.open(baseline, 'r|gz') as source:
                    for member in source:
                        name = name_in(member, 'android12l-usb-v0.1.0')
                        if member.isdir():
                            continue
                        if name in original or member.size > disk_size:
                            raise ValueError('Oversized/duplicate baseline file: ' + name)
                        stream = source.extractfile(member)
                        if name == 'SHA256SUMS':
                            if expected is not None or member.size > 1024**2:
                                raise ValueError('Invalid baseline checksum file')
                            expected = sums(stream.read())
                            continue
                        if name in files:
                            reader = HashedReader(stream)
                            while reader.read(8 * 1024**2):
                                pass
                            original[name] = reader.digest.hexdigest()
                        else:
                            original[name] = add(name, member.size, member.mode, stream)
                        if name == 'data/android-arm64.img' and (member.size != disk_size or original[name] != disk_sha):
                            raise ValueError('Public disk checksum/size mismatch')
                if original != expected or original.get('data/android-arm64.img') != disk_sha:
                    raise ValueError('Baseline checksums/file set mismatch')
                if 'data/android-arm64.img' in files:
                    raise ValueError('Overlay must not replace the public disk')
                for name, (data, mode) in sorted(files.items()):
                    add(name, len(data), mode, io.BytesIO(data))
                checksums = ''.join(f'{value}  {name}\n' for name, value in sorted(actual.items())).encode()
                add('SHA256SUMS', len(checksums), 0o600, io.BytesIO(checksums))
        temporary.rename(output)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    manifest_path = output.parent / (prefix + '-userspace-manifest.json')
    manifest_path.write_bytes(manifest_data)
    (output.parent / 'SHA256SUMS').write_text(''.join(
        f'{sha_file(path)}  {path.name}\n' for path in [output, manifest_path]))
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--overlay', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    names = subprocess.check_output(['git', 'ls-files', 'README.md', 'docs'], cwd=ROOT, text=True).splitlines()
    docs = {name: ((ROOT / name).read_bytes(), 0o600) for name in names}
    package(args.baseline, args.overlay, args.output, docs)
    print('Packaged pristine Android disk and native Linux/macOS NCM runtime')


if __name__ == '__main__':
    main()
