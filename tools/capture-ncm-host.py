#!/usr/bin/env python3
"""Bounded, passive macOS NCM driver/interface timeline and existing unified logs.

Never configures logging, opens USB interfaces, reads the driver's interrupt
endpoint, or changes host settings. Ordinary unprivileged logs may not contain
USB payload bytes; this records that limitation instead of claiming receipt.
"""
import argparse
import json
from pathlib import Path
import platform
import plistlib
import re
import subprocess
import signal
import threading
import time

STOP = threading.Event()

FIELDS = ('IOLinkStatus', 'IOLinkSpeed', 'IOActiveMedium', 'IOLinkActiveCount', 'BSD Name', 'IOBSDName', 'IORegistryEntryID', 'IORegistryEntryName')


def scalar(value):
    if isinstance(value, bytes):
        return {'hex': value[:512].hex(), 'truncated': len(value) > 512}
    if isinstance(value, dict):
        return {str(k): scalar(v) for k, v in list(value.items())[:32]}
    if isinstance(value, list):
        return [scalar(v) for v in value[:32]]
    if isinstance(value, str):
        return value[:4096]
    return value if value is None or isinstance(value, (int, float, bool)) else str(type(value))


def summarize(value):
    rows, interfaces = [], set()
    def walk(node):
        if isinstance(node, dict):
            row = {k: scalar(node[k]) for k in FIELDS if k in node}
            if row:
                rows.append(row)
            for key in ['BSD Name', 'IOBSDName', 'IORegistryEntryName']:
                if isinstance(node.get(key), str) and re.fullmatch(r'en\d+', node[key]):
                    interfaces.add(node[key])
            for child in node.values():
                walk(child)
        elif isinstance(node, list):
            for child in node:
                walk(child)
    walk(value)
    return rows, sorted(interfaces)


def command(args, timeout=2):
    try:
        result = subprocess.run(args, capture_output=True, timeout=timeout)
        return dict(command=args, returncode=result.returncode,
                    stdout=result.stdout.decode(errors='replace')[:65536],
                    stderr=result.stderr.decode(errors='replace')[:4096]), result.stdout
    except (OSError, subprocess.TimeoutExpired) as error:
        return dict(command=args, error=str(error)), b''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--duration', type=float, default=240)
    parser.add_argument('--interval', type=float, default=1)
    parser.add_argument('--output', type=Path, default=Path('logs/ncm-host-timeline.jsonl'))
    args = parser.parse_args()
    if not 1 <= args.duration <= 600 or not .5 <= args.interval <= 10:
        parser.error('duration must be 1..600, interval .5..10 seconds')
    if platform.system() != 'Darwin':
        parser.error('macOS driver capture requires a macOS host')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + args.duration
    log = None
    threads = []
    limit_reached = threading.Event()
    log_path = args.output.with_suffix('.unified.jsonl')
    with log_path.open('wb') as raw, args.output.with_suffix('.unified.stderr').open('wb') as errors, args.output.open('w') as out:
        try:
            try:
                log = subprocess.Popen(['/usr/bin/log', 'stream', '--style', 'ndjson', '--level', 'debug',
                                        '--predicate', 'eventMessage CONTAINS[c] "NCM" OR eventMessage CONTAINS[c] "1f3a" OR eventMessage CONTAINS[c] "efeb"'],
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True)
                def drain(stream, output, limit):
                    while limit > 0:
                        chunk = stream.read(min(4096, limit))
                        if not chunk:
                            return
                        output.write(chunk)
                        output.flush()
                        limit -= len(chunk)
                    limit_reached.set()
                    if log.poll() is None:
                        log.terminate()
                for stream, output, limit in [(log.stdout, raw, 4 * 1024 * 1024), (log.stderr, errors, 65536)]:
                    thread = threading.Thread(target=drain, args=(stream, output, limit), daemon=True)
                    thread.start()
                    threads.append(thread)
            except OSError as error:
                out.write(json.dumps(dict(log_stream_error=str(error))) + '\n')
            while not STOP.is_set() and time.monotonic() < deadline:
                sample = dict(host_utc_ns=time.time_ns(), host_monotonic_ns=time.monotonic_ns(),
                              drivers={}, interfaces={}, host_interrupt_bytes_verified=False)
                names = set()
                for driver in ['AppleUSBNCMControl', 'AppleUSBNCMData']:
                    if STOP.is_set():
                        break
                    status, data = command(['/usr/sbin/ioreg', '-a', '-r', '-c', driver])
                    try:
                        rows, found = summarize(plistlib.loads(data))
                        sample['drivers'][driver] = dict(properties=rows, returncode=status.get('returncode'))
                        names.update(found)
                    except (ValueError, plistlib.InvalidFileException):
                        sample['drivers'][driver] = status
                for name in sorted(names):
                    if STOP.is_set():
                        break
                    sample['interfaces'][name] = dict(ifconfig=command(['/sbin/ifconfig', name])[0],
                                                     netstat=command(['/usr/sbin/netstat', '-I', name, '-n', '-b'])[0])
                sample['log_stream_returncode'] = log.poll() if log else None
                sample['log_stream_limit_reached'] = limit_reached.is_set()
                out.write(json.dumps(sample) + '\n')
                out.flush()
                STOP.wait(min(args.interval, max(0, deadline - time.monotonic())))
        finally:
            if log and log.poll() is None:
                log.terminate()
                try:
                    log.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    log.kill()
                    log.wait(timeout=3)
            for thread in threads:
                thread.join(timeout=3)
            if log:
                log.stdout.close()
                log.stderr.close()
    print('Saved passive NCM host timeline: ' + str(args.output) + '; USB interrupt bytes require a separate host capture source')


def terminate_capture(signum, frame):
    STOP.set()


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, terminate_capture)
    main()
