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
CI run does not establish AppleUserNCM binding or interrupt delivery.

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

## Interrupt notifications and hardware acceptance

The pinned f_ncm source sends SPEED_CHANGE followed by NETWORK_CONNECTION.
SET_INTERFACE on the data interface calls ncm_notify; opening usb0 sets is_open
and requests the same sequence with Connected=1. This follows the
[Linux NCM implementation](https://github.com/orangepi-xunlong/linux-orangepi/blob/3a4a29414d558664847202f4d8919b8ab8bcf4a8/drivers/usb/gadget/function/f_ncm.c)
and the required NCM notifications in the
[USB NCM specification](https://www.usb.org/sites/default/files/NCM11.pdf).
The additional patch checks interrupt endpoint enable failures and logs alt
settings, interface open, notification queue return values and completions.
The existing sunxi PIO workaround remains enabled. PIO request completion can
precede the host reading the FIFO; kernel logs alone are not host receipt proof.

Acceptance still requires a macOS 15 host with SIP enabled and an unprivileged
user, and the physical board. Record the Actions run/commit and artifact hashes,
then verify all of these on the same boot:

- USB 1f3a:efeb, 480 Mbps, AppleUserNCM binding, active link/IOLinkStatus and
  automatic DHCP 192.168.246.1/30, without host configuration changes.
- A USB trace showing interrupt IN SPEED_CHANGE and Connected=1 received by
  the host after data alt 1/interface open. Do not infer delivery from logs alone.
- More than 10,000 outbound host packets without TX freeze, with Android
  boot_completed=1 and a working ADB connection on port 5555.
- Normal stop: Android flush, live FEL 1f3a:efe8 proof, owned server release and
  clean F2FS checkpoint checks, without unplugging.
- Repeat boot/stop on Linux with cdc_ncm before claiming Linux NCM support.

The launcher retains existing upload/disk/control logs under logs/. With live
kernel logging, `opi_ncm:` messages appear in the UDP kernel log once the host
address is available. Early messages may precede DHCP; host USB captures remain
necessary for diagnosing a link that never activates. If a notification remains
pending on ep 0x84, NCM alone has not resolved that UDC/host failure.
