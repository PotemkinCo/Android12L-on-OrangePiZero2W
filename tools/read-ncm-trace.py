#!/usr/bin/env python3
"""Read NCM diagnostics without DHCP: vendor EP0 while live, or RAM in FEL.

Never detaches a driver, claims an interface, writes SPI or changes host network.
FEL --initialize-ram executes the existing SPL and arms the upload watchdog;
retention across reset/DRAM training is hardware-dependent and CRC-validated.
"""
import argparse
import ctypes as C
import ctypes.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from ncm_trace import BASE, SIZE, decode, configuration

ROOT = Path(__file__).resolve().parent.parent


def read_usb():
    library = ctypes.util.find_library('usb-1.0')
    if not library:
        raise RuntimeError('Native libusb-1.0 is required for the read-only EP0 trace')
    usb = C.CDLL(library)
    usb.libusb_init.argtypes = [C.POINTER(C.c_void_p)]
    usb.libusb_open_device_with_vid_pid.argtypes = [C.c_void_p, C.c_uint16, C.c_uint16]
    usb.libusb_open_device_with_vid_pid.restype = C.c_void_p
    usb.libusb_control_transfer.argtypes = [C.c_void_p, C.c_uint8, C.c_uint8,
                                          C.c_uint16, C.c_uint16, C.c_void_p,
                                          C.c_uint16, C.c_uint]
    usb.libusb_close.argtypes = [C.c_void_p]
    usb.libusb_exit.argtypes = [C.c_void_p]
    ctx = C.c_void_p()
    if usb.libusb_init(C.byref(ctx)):
        raise RuntimeError('libusb initialization failed')
    handle = None
    try:
        handle = usb.libusb_open_device_with_vid_pid(ctx, 0x1F3A, 0xEFEB)
        if not handle:
            raise RuntimeError('Cannot open live 1f3a:efeb; no driver detached. Use FEL capture after recovery if EP0 access is unavailable')
        data = bytearray()
        for offset in range(0, SIZE, 1024):
            buf = C.create_string_buffer(1024)
            count = usb.libusb_control_transfer(handle, 0xC0, 0x5A, offset, 0x4F50,
                                               buf, len(buf), 2000)
            if count != len(buf):
                raise RuntimeError(f'EP0 trace read failed at {offset:#x}: libusb result {count}')
            data.extend(buf.raw)
        # Standard read-only active configuration descriptor (all alts/endpoints).
        buf = C.create_string_buffer(4096)
        count = usb.libusb_control_transfer(handle, 0x80, 6, 0x0200, 0, buf, len(buf), 2000)
        descriptors = buf.raw[:count] if count > 0 else b''
        return bytes(data), descriptors
    finally:
        if handle:
            usb.libusb_close(handle)
        usb.libusb_exit(ctx)


def read_fel(initialize):
    def fel(*args):
        subprocess.run(['bash', str(ROOT / 'tools/host-sunxi-fel.sh'), *args],
                       cwd=ROOT, check=True, timeout=30, stdout=sys.stderr)
    if initialize:
        fel('writel', '0x030090b4', '0x16aa0001', 'writel', '0x030090b8',
            '0x16aa00b1', 'writel', '0x030090b0', '0x14af')
        fel('spl', 'prepared/bootloader/u-boot-watchdog-safe.bin')
    with tempfile.TemporaryDirectory(prefix='opi-ncm-fel-') as temp:
        path = Path(temp) / 'trace.bin'
        fel('read', hex(BASE), hex(SIZE), str(path))
        return path.read_bytes(), b''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fel', action='store_true', help='read DRAM via native FEL instead of live EP0')
    parser.add_argument('--initialize-ram', action='store_true', help='FEL only: run existing SPL before reading; may affect retention')
    parser.add_argument('--input', type=Path, help='decode an existing raw trace without device access')
    parser.add_argument('--output', type=Path, default=ROOT / 'logs/ncm-trace.json')
    args = parser.parse_args()
    if args.initialize_ram and not args.fel:
        parser.error('--initialize-ram requires --fel')
    if args.input and (args.fel or args.initialize_ram):
        parser.error('--input cannot be combined with device access')
    raw, descriptors = ((args.input.read_bytes(), b'') if args.input else
                        read_fel(args.initialize_ram) if args.fel else read_usb())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.with_suffix('.bin').write_bytes(raw)
    result = decode(raw)
    if not result['records']:
        raise ValueError('No complete CRC-valid trace records; raw dump saved for diagnosis')
    if descriptors:
        args.output.with_suffix('.descriptors.bin').write_bytes(descriptors)
        result['configuration_descriptor_hex'] = descriptors.hex()
        result['configuration'] = configuration(descriptors)
    result['channel'] = 'file' if args.input else 'fel' if args.fel else 'vendor-ep0'
    result['host_interrupt_receipt_verified'] = False
    args.output.write_text(json.dumps(result, indent=2) + '\n')
    print(f'Saved {len(result["records"])} records; {result["rejected_records"]} torn/corrupt records: {args.output}')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
