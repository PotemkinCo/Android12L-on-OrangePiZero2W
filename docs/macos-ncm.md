# Experimental macOS CDC-NCM boot overlay

The `macOS NCM boot artifact` GitHub Actions workflow builds Linux 5.4.125
with the v0.1.0 source patch, Android Clang r416183b1/12.0.7, and a separate
NCM patch. Kernel compilation runs entirely in Actions. Run it from the Actions
page with **Run workflow**, or push the `macos-cdc-ncm` branch. Action revisions,
release inputs and upstream source hashes are pinned; compiler files are checked
against upstream Git blob IDs. Build timestamps and archive metadata are fixed.
Packaged payload checks and host CLI smoke checks run on macOS 15 and Linux
runners, without USB access. The Ubuntu runner and apt packages are not a hermetic toolchain snapshot, so
bit-for-bit reproducibility across future runner updates is not claimed.

Download `android12l-macos-ncm-boot` from a successful run. It contains a tarball,
its SHA256SUMS and the generated userspace-manifest.json. The tarball has its own
SHA256SUMS for every packaged file. This is a **boot overlay**, without an Android
disk. It is pending hardware validation on both macOS 15 and Linux; a successful
CI run does not establish AppleUSBNCMControl/AppleUSBNCMData binding or interrupt delivery.

The reported macOS 15 ECM failure is an inactive AppleUserECM link despite
received frames, followed by the existing clean recovery to FEL. NCM is a
candidate fix; switching protocols alone does not prove the interrupt IN path
works on this controller.

## Use with the v0.1.0 runtime

Use a stopped, disposable copy of the v0.1.0 runtime directory. Do not overlay
files while its disk server is running. Keep the original ECM runtime separately.
Verify and extract the downloaded artifact:

```sh
shasum -a 256 -c SHA256SUMS
tar xzf android12l-macos-ncm-boot.tar.gz
cd android12l-macos-ncm-boot
shasum -a 256 -c SHA256SUMS
```

Copy the extracted overlay's contents into the stopped disposable runtime copy.
Its `data/android-arm64.img` stays unchanged. The overlay SHA256SUMS covers only
the supplied files; the original disk checksum is in the v0.1.0 archive. Then,
from that runtime directory:

```sh
python3 tools/start-android-usb.py --check
python3 tools/start-android-usb.py
adb connect 192.168.246.2:5555
adb -s 192.168.246.2:5555 shell getprop sys.boot_completed
python3 tools/stop-android-usb.py
```

The existing native FEL/libusb host setup is still required (see host-setup.md
in the runtime). These commands require neither sudo nor SIP changes on macOS.
No host network, power, firewall or default-route settings are modified.
The existing board's FEL setup must not be reapplied just to try NCM.

## Build and compatibility contracts

`--ncm` selects CONFIG_USB_G_NCM=y and CONFIG_USB_F_NCM=y and disables the ECM,
serial and composite gadgets. The Linux ECM configuration and default build
commands retain their original behavior. Both builds use the portable
`Image.usbnet` payload paths in their own isolated directories. The generated
boot text/script use g_ncm, PID 0xefeb, OrangePi-Android-USB-NCM and the original
MAC addresses. The published v0.1.0 ECM artifact is unchanged.

The CI build checks all unchanged vendor_dlkm modules' vermagic and imported
symbol CRCs (including inter-module exports) against the new kernel before it
packages anything. Failure stops the artifact rather than silently substituting
incompatible modules. No AOSP/OmniROM or disk rebuild is performed. This supports
the baseline disk module set; privately replaced kernel modules are outside the
check's scope. Matching newly compiled modules are built for verification, but
are not installed onto the existing disk.

The RAM bootstrap is unchanged: 192.168.246.2/30 board, DHCP lease
192.168.246.1/30 host without router/DNS, table 246 rule at pref 0, root-owned
reverse NBD on port 5555, 512 MiB logical zram, 300-second watchdog guard and
120-second disk-attach recovery. The watchdog-safe RAM bootloader is regenerated
by the existing helper without changing executable images or SPI.

## Interrupt-IN transport and notification sequencing

The original vendor sunxi PIO code completed a request immediately after copying
its final packet into the FIFO. The NCM patch now keeps interrupt-IN requests
queued until a TX interrupt with TXPKTRDY clear reports FIFO consumption. It
checks FIFO busy before writing and kicks a request queued by a completion
callback after the previous request is removed. The 16-byte SPEED_CHANGE and
8-byte NETWORK_CONNECTION packets each retain their request until this boundary.
Bulk PIO is unchanged. This is a source-level fix; successful delivery on the
physical controller must still be verified.

One delayed worker owns NCM notification submission. Repeated alt/open events
cannot restart SPEED while CONNECT is pending. A generation counter preserves
state changes during an in-flight CONNECT. Connected=1 requires both data alt 1
and an open netdev. Endpoint enable errors propagate; queue and completion errors
retry at most five times with bounded backoff. Disable stops scheduling; unbind
joins the worker before freeing its request. An unconsumed request is left owned
by the controller rather than overwritten; the existing boot watchdog/FEL
recovery remains the final timeout. No carrier override is introduced.

The Actions harness compiles the actual patched NCM worker and PIO C functions
against fake endpoints with address/undefined-behavior sanitizers. It exercises
open/alt order, dirty in-flight state, CONNECT starvation, retry exhaustion,
disabled endpoints and FIFO busy/consumption. It does not emulate a USB host or
prove electrical packet delivery. Physical Linux cdc_ncm and macOS acceptance
remain pending. The original v0.1.0 ECM release assets are unchanged.

## Diagnostics without DHCP

The NCM DTB reserves 64 KiB at physical 0x4f910000 as no-map RAM, outside all
upload regions. The kernel refuses to map a recorder without the matching DT
reservation. It stores 255 fixed-size timestamped records, overwriting oldest
entries. A sequence commit and CRC over timestamp/length/text allow the reader
to reject torn or corrupt records. No disk, DHCP, kernel log receiver or Android
userspace is needed for recording.

Recorded events include UDC state/control setup (SET_CONFIGURATION and every
SET_INTERFACE), raw descriptor responses and endpoint enable/disable parameters,
netdev open/close and gether carrier/connect, NCM class requests/responses and
NTB input-size data, notification headers/payloads/queue results/completions, and
interrupt-IN queue/FIFO/IRQ transitions. Bulk packet traffic is not logged per
packet. Early events can wrap out of the bounded ring.

While 1f3a:efeb is enumerated, a read-only device-recipient vendor EP0 request
(0xc0/0x5a, wIndex 0x4f50, wValue byte offset) reads only this reserved window.
The host tool uses native libusb without detaching drivers or claiming an
interface:

```sh
python3 tools/read-ncm-trace.py --output logs/ncm-live-trace.json
```

It also reads the standard configuration descriptor, saving the raw bytes and
an interface/alt/endpoint summary. It does not issue SET requests. Actual macOS
permission to read EP0 while AppleUSBNCMControl/Data own the interfaces must be
verified; a failure is reported instead of detaching the drivers. The launcher
makes one bounded EP0 capture attempt when the DHCP address is absent, and
reports disk bind/connect errors. The kernel recovery path remains enabled.

After watchdog recovery to FEL, the next start automatically attempts to collect
the prior recorder after SPL RAM initialization and before RAM probes or payload
uploads. For a separate recovery capture, with the stopped board in live FEL:

```sh
python3 tools/read-ncm-trace.py --fel --initialize-ram --output logs/ncm-recovered-trace.json
```

This executes the existing RAM-only SPL with an upload watchdog, then reads the
fixed region. It neither boots Android nor writes SPI. DRAM retention across a
watchdog reset and SPL training is hardware-dependent and remains unverified.
Missing magic, bad geometry or no complete CRC-valid records cause capture
failure; individual torn/corrupt records are excluded and counted. A cold power loss can erase the recorder. If SPL has already initialized
RAM in the same FEL session, omit --initialize-ram. An existing raw dump can be
checked without USB using --input logs/ncm-recovered-trace.bin.

## Physical acceptance gate — pending

The reported macOS15.7.3 run bound AppleUSBNCMControl (2/13) and AppleUSBNCMData
(10/0, protocol1), received17 frames/1,090bytes, but stayed at IOLinkStatus1
(valid, active bit clear), speed0 and zero outbound packets. This is a reported
failure, not a passing NCM test. Earlier AppleUserNCM references were incorrect;
the host drivers in this report are AppleUSBNCMControl and AppleUSBNCMData.

A passing software build is a candidate artifact. Hardware status stays pending
in userspace-manifest.json until evidence from the same physical boot establishes:

- macOS15 with SIP enabled and an unprivileged user, USB1f3a:efeb at480Mbps,
  AppleUSBNCMControl/Data binding, IOLinkStatus active bit set (3), enX active,
  and automatic192.168.246.1/30 DHCP without static IP or host setting changes.
- Live control alt0/data alts0/1, interrupt-IN maxpacket at least16 and bInterval,
  GET_NTB_PARAMETERS, SET_NTB_INPUT_SIZE/format and packet-filter transactions.
- Host USB receipt of nonzero SPEED_CHANGE and Connected=1 after alt1/open.
  The RAM recorder alone cannot establish host-visible receipt or driver behavior.
- More than10,000 outbound host packets without a freeze, working reverse NBD,
  sys.boot_completed=1 and ADB on port5555.
- Normal stop, flush, live FEL1f3a:efe8 proof, owned server release and clean F2FS
  checkpoint checks without unplugging; repeat boot/stop with Linux cdc_ncm.

No physical pass is asserted by this implementation or its CI checks.
