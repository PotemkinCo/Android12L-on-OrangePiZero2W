# Experimental macOS CDC-NCM boot overlay

The `Linux and macOS USB runtime` GitHub Actions workflow builds Linux 5.4.125
with the v0.1.0 source patch, Android Clang r416183b1/12.0.7, and a separate
NCM patch. Kernel compilation runs entirely in Actions. Run it from the Actions
page with **Run workflow**. It also runs automatically on every push to `main`
and the listed development branches. Action revisions,
release inputs and upstream source hashes are pinned; compiler files are checked
against upstream Git blob IDs. Build timestamps and archive metadata are fixed.
Packaged payload checks and host CLI smoke checks run on macOS 15 and Linux
runners, without USB access. The Ubuntu runner and apt packages are not a hermetic toolchain snapshot, so
bit-for-bit reproducibility across future runner updates is not claimed.

Download `android12l-usb-linux-macos` for a complete runtime: extract its ZIP,
verify `SHA256SUMS`, then extract `android12l-usb-ncm.tar.gz`. It includes the
unchanged pristine v0.1.0 Android disk and native tools for Linux x86_64,
macOS Intel and macOS Apple Silicon. Python 3.10+ and ADB are still host
prerequisites; a compiler, Homebrew libusb and libfdt are unnecessary for these
bundled tools. Their non-system libraries are linked statically, with source,
licenses and rebuild/relink instructions included. The full archive has its
own checksums and manifest; CI verifies every file, the original disk hash and
the launcher on all three host platforms without USB access.

Download `android12l-macos-ncm-boot` for the smaller overlay. It contains a tarball,
its SHA256SUMS and the generated userspace-manifest.json. The tarball has its own
SHA256SUMS for every packaged file. This is a **boot overlay**, without an Android
disk. The H616 FIFO correction below passed a complete macOS 15 hardware
boot/traffic/normal-stop test. Physical Linux cdc_ncm validation remains pending;
CI smoke checks alone do not establish hardware behavior.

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

The overlay also includes native FEL/libusb tools (see host-setup.md in the
runtime). These commands require neither sudo nor SIP changes on macOS.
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

## Post-PR #3 notification framing candidate

The reported macOS 15.7.3 test passed live EP0 capture (128 valid records, no
rejections), software FEL recovery and detached-server stop with a released lock
and clean checkpoints. The live sequence supplied for records 27–116 shows:

| Event | Device monotonic time (s) |
|---|---:|
| Data alt 1 | 3.372683 |
| Netdev open | 3.372709 |
| SPEED_CHANGE loaded / completed | 3.372952 / 3.401247 |
| Connected=1 loaded / completed | 3.401268 / 3.433248 |

Those valid records establish the device-side order and roughly 32 ms polling
cadence. They do not show what completed host read buffers contained. Packet
ACK/FIFO completion and host read completion are different boundaries.

The previous endpoint's wMaxPacketSize was 16. A 16-byte SPEED_CHANGE exactly
fills that packet; for a host read buffer larger than 16, the following 8-byte
NETWORK_CONNECTION can terminate the same interrupt transfer, yielding 24 bytes.
A host parser expecting one CDC notification per completed read may then fail to
handle the connection notification. This is a testable explanation, not a proven
observation about AppleUSBNCMControl on the user's Mac.

This candidate changes only the NCM notification endpoint maximum packet size
to 32 (FS/HS/SS and the SS companion). Notification payloads remain 16 and 8 bytes,
so each is now a short packet and terminates the host transfer independently.
USB interrupt-transfer completion rules are specified in USB 2.0 section 5.7.3;
see the [USB 2.0 specification](https://www.usb.org/document-library/usb-20-specification).
Endpoint address 0x84, polling intervals, bulk endpoints, notification contents,
link-state conditions, USB identity, boot/disk contracts and the passing PR #3
host tools are retained. No static IP, carrier override or host change is used.

CI tests the emitted packet lengths through the actual PIO C function and a
USB transfer-completion model for host reads of 16/32/64/256 bytes. It reproduces
the old 24-byte coalescing case for an oversized read and verifies separate
16/8-byte transfers with MPS 32. Staging inspects the descriptor structures in
the actual compiled ARM64 Image, including SS companion agreement, rather than
trusting a source constant or manifest. The compiled values are recorded in the
build receipt and userspace-manifest.json.

The metadata-only macOS CI audit found AppleUSBNCMControl/Data and their CDC
notification handler symbols on macOS 15.7.9. It did not determine the host
interrupt read length or parser behavior on the user's 15.7.3 host. No Apple
binary/disassembly is part of this artifact. The short-packet candidate subsequently failed the macOS hardware test: the
link remained inactive. The FIFO correction and successful macOS results below
supersede that candidate; physical Linux cdc_ncm validation remains pending.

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
prove electrical packet delivery. The FIFO correction below passed macOS
hardware acceptance; physical Linux cdc_ncm validation remains pending.
The original v0.1.0 ECM release assets are unchanged.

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
The artifact includes self-contained native EP0 helpers for Darwin arm64,
Darwin x86_64 and Linux x86_64, with libusb 1.0.29 linked statically. They are
built in Actions from SHA256-pinned libusb source; no runtime dependency install
or Python dynamic-library discovery is needed. The helper opens only the target
device and performs read-only EP0 requests without claiming interfaces or
detaching drivers:

```sh
python3 tools/read-ncm-trace.py --output logs/ncm-live-trace.json
```

It also reads the standard configuration descriptor and selected configuration/
alternate settings, saving the raw bytes and an interface/alt/endpoint summary.
High-speed interrupt bInterval must be 1..16, maxpacket at least 16, and data
alt 1 must contain a bulk IN/OUT pair. Descriptor validation does not establish
that the driver accepted notification payloads. It does not issue SET requests. Actual macOS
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

## Native EP0 backend and passive host evidence

`python3 tools/read-ncm-trace.py --probe-backend` checks backend availability
without accessing USB. The packaged native helper is preferred; OPI_NCM_EP0 can
select another native helper. A helper beside OPI_SUNXI_FEL is also supported.
Only when no helper is available does the tool try OPI_LIBUSB1_PATH or Python's
find_library as a dynamic-library fallback. Missing backend and USB access errors
are reported separately. A permissions/exclusive-driver error never triggers
an automatic detach, dependency install or host configuration change.

Each native directory includes libusb source, its LGPL license, the static
library, helper source/object and RELINK.txt. The object can be relinked with a
modified library. macOS runners check the executable has no libusb dylib
reference, then both Intel and ARM runners exercise the packaged helper with an
invalid dynamic-library override to verify the static backend is selected.

For NCM on macOS, the launcher also starts a bounded passive host timeline for
up to 240 seconds. It records host UTC/monotonic timestamps, existing
AppleUSBNCMControl/Data IORegistry link properties, associated enX ifconfig and
packet counters, and already-available unified logs. It never enables new system
logging, reads the driver's interrupt endpoint, or configures the network.
Capture ends with the launcher or its duration limit; stdout/stderr from the log
stream are capped at 4 MiB/64 KiB. An explicit capture is available as:

```sh
python3 tools/capture-ncm-host.py --duration 120 --output logs/ncm-host-timeline.jsonl
```

Ordinary unprivileged macOS logs may omit USB payload bytes or deny access.
That limitation is recorded. This tool cannot manufacture a host USB packet
trace, and it does not claim host receipt from device-side completions. No raw
interrupt-IN capture has been acquired from the user's Mac in this session.

If an independently acquired host USB capture is available, --host-usb-events
can import a JSON array of records with source="host-usb-capture", integer
vid=7994, pid=61419, endpoint=132, direction="in", status=0, actual_length,
positive host_utc_ns and payload_hex. These are successful efeb/0x84 transfers,
not a copy of the device log. The decoder validates CDC headers/lengths, nonzero
speed and Connected values, matches exact payload bytes to device completions,
and includes preceding FIFO-consumed records. Repeated identical payloads remain
ambiguous. Host UTC and device monotonic clocks are not automatically aligned;
the report preserves both domains and external acquisition provenance.

## Negotiation evidence and the PR #2 hardware report

The supplied PR #2/run 46255130036 report recovered 113 valid RAM records and
rejected 4, including GET_NTB_PARAMETERS, SET_CRC_MODE=0, SET_NTB_FORMAT=0 and
SET_ETHERNET_PACKET_FILTER=30. SET_NTB_INPUT_SIZE was not present among the valid
records. This is incomplete observation, so it cannot prove the host never sent
that request. Raw capture files were not available for independent examination.

The pinned kernel's ncm_reset_values initializes fixed_in_len to 16,384 bytes,
matching its advertised dwNtbInMaxSize. [USB NCM section 9.2](https://www.usb.org/sites/default/files/NCM11.pdf)
specifies that selecting data alt 0 restores the advertised maximum input size;
section 7.2.7 describes selecting a different limit. The request is required to
be supported; its absence in surviving logs does not establish the cause of an
inactive link. Continuing with the default, stopping negotiation earlier and
lost records remain possible explanations. The decoder reports request presence
and observation gaps without inventing an effective negotiated size or issuing
SET requests itself. No speculative gadget negotiation change is included.

The same report observed successful device-side SPEED_CHANGE/Connected=1
completions but IOLinkStatus=1 and no TX/DHCP. Those completions did not establish
host acceptance. The inactive macOS link remains unresolved; physical acceptance
is still pending. The reported dynamic-libusb discovery and ignored-SIGINT stop
failures are addressed by the packaged native helper and verified-owner SIGTERM.

After live FEL proof, stop sends SIGTERM to the PID/token/path-verified server.
The server handles TERM by unwinding its socket and fsync/closing its locked
image; the existing bounded lock-release wait and F2FS checkpoint checks remain.
It never signals a mismatched owner, kills a server before FEL proof, or repairs
an unclean filesystem. Software cannot guarantee clean checkpoints after an
unclean guest reset; those failures are still reported rather than relabeled.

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

## H616/H618 FIFO layout correction

The pinned vendor source incorrectly includes SUN50IW9 in the 8 KiB FIFO
layout. EP4 interrupt IN is placed at byte 5632, while bulk EP1 IN/OUT are
at 512/1536. The H616 user manual section 9.4.1 specifies 4 KiB plus the
64-byte EP0 FIFO. Selecting an 8 KiB size in USBC_ConfigFIFO_Base only
updates software bookkeeping; it does not enlarge hardware SRAM.
See the [H616 manual](https://linux-sunxi.org/images/2/24/H616_User_Manual_V1.0_cleaned.pdf).

This NCM overlay selects the existing 4 KiB vendor layout for SUN50IW9:
EP1 IN/OUT use single 512-byte banks at 512/1024, and EP4 uses a 512-byte
bank at 3584. EP5 is excluded consistently from the endpoint array and
interrupt loop. Other SoCs retain their existing layout. The baseline ECM
patch/configuration and v0.1.0 artifact are unchanged.

Read-only inspection of macOS 15 driver symbols and notification handlers
found that NETWORK_CONNECTION uses nonzero wValue, and SPEED_CHANGE requires
wLength >= 8 and reads two little-endian 32-bit speeds. The common CDC
completion handler requires success and at least eight received bytes, then
passes the buffer to the class callback. The traced notification fields meet
these checks; an out-of-range FIFO is a transport defect that descriptor or
notification-order changes cannot correct. No Apple binary is distributed.

CI preprocesses the actual patched FIFO table for SUN50IW9 and an 8 KiB
SoC, checking bounds, non-overlap, EP4 placement and EP5 availability. A green
build alone does not establish a live link or successful Android shutdown.


### Verified macOS 15 hardware result

On 2026-11-29, the Actions-built FIFO correction passed all of these gates
on one real Orange Pi Zero 2W boot with a macOS 15 host:

- USB 1f3a:efeb at 480 Mb/s, with AppleUSBNCMControl and AppleUSBNCMData.
- IOLinkStatus=3, active Ethernet interface and automatic DHCP lease
  192.168.246.1/30 from 192.168.246.2; no host configuration change.
- Reverse NBD on port 5555 served Android, and ADB at 192.168.246.2:5555
  returned sys.boot_completed=1.
- 163,190 host outbound packets with zero input/output interface errors.
  A 32 MiB ADB stream to /dev/null completed in 3.37 seconds.
- Normal stop received the Android shutdown acknowledgment, verified live
  FEL 1f3a:efe8, confirmed the owned disk server exited and acquired the
  image lock. Both F2FS checkpoint CRCs and footers verified, and both
  checkpoint packs had clean-unmount flags.

The live recorder contained 122 valid records with zero corrupt records,
including EP4 FIFO=3584 and completed speed/connection notifications. Earlier
failed tests used FIFO=5632 with the same notification payloads and endpoint
maximum packet size. This establishes the misplaced FIFO as the link defect;
changing NCM negotiation, notification order or host settings was unnecessary.

Actions run `46275913010` passed all seven jobs. Kernel compilation, the actual C harnesses, module ABI
verification and packaging ran in Actions. The downloaded archive and its
inner payload checksums passed; independent compiled-image inspection confirmed
the seven-entry FIFO table and EP4 address. The tested archive SHA256 was
`3dc446fcd06cd06b6f1fc2c151dfae0bbbf9e11401b9f5b3efd7779c866d6eda`.

The unchanged v0.1.0 runtime supplied the disposable test disk; all disposable
test copies were removed after the normal stop. The baseline ECM source patch,
configuration and default build commands are unchanged. Linux host smoke tests
passed, but a new physical Linux ECM/NCM boot was not performed in this test.
