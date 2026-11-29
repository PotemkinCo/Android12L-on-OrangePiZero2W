# Host setup

The current NCM package includes native USB uploader, diagnostics and board
preparation tools for Linux x86_64 and macOS Intel/Apple Silicon. Install Python
3.10+ and ADB; no native compilation is needed. libusb and libfdt are linked
statically, while standard OS libraries are used normally. The v0.1.0 ECM
archive and other host architectures retain the source-build instructions below.

## Ubuntu/Debian

```sh
sudo apt-get update
sudo apt-get install python3 adb
printf '%s\n' 'SUBSYSTEM=="usb", ATTR{idVendor}=="1f3a", MODE="0660", TAG+="uaccess"' | sudo tee /etc/udev/rules.d/70-orangepi-usb.rules
sudo udevadm control --reload-rules
```

Reconnect USB after installing that rule. It grants the active local desktop
session USB access. Headless sessions may need an administrator to grant device
access separately; do not run the Android disk server as root to work around it.
For source builds with the older v0.1.0 archive, also install `gcc make
pkg-config libusb-1.0-0-dev zlib1g-dev libfdt-dev perl` and run its native build
helpers.

## macOS

For the current NCM package, if Python and ADB are absent, Homebrew can supply them:

```sh
brew install python
brew install --cask android-platform-tools
```

The bundled native tools are selected automatically. `OPI_SUNXI_FEL` can select
an existing compatible uploader. For the older v0.1.0 archive, install Apple's
command-line tools, `brew install libusb zlib dtc pkgconf`, then run both native
build helpers from its README. The Linux ELF uploader is not used on macOS.
The NCM FIFO correction passed a macOS 15 hardware boot/traffic/stop test.

## USB network

The board supplies DHCP over standard USB Ethernet (NCM in the current package,
ECM in v0.1.0). The USB adapter must
receive **192.168.246.1, mask255.255.255.252**, with **no router and no DNS**.
Android is **192.168.246.2**. Do not configure Internet sharing.

**Linux with NetworkManager:** while the launcher is running, open a second
terminal in the extracted folder and run:

```sh
bash tools/setup-usb-network-linux.sh
```

It discovers the Orange Pi adapter and activates a USB-only DHCP profile with
no default route or DNS. It does not change your Wi-Fi/default connection.
Subsequent boots can reuse that profile. Other Linux network managers must
configure the same adapter for DHCP; the helper requires NetworkManager.

**macOS:** the native NCM drivers create an Ethernet service and obtain
192.168.246.1 automatically using DHCP. The macOS 15 hardware test required no
static IP, network edits, driver detachment or SIP changes. If the interface
stays inactive or gets no lease, the launcher's bounded diagnostics record the
failure and the board retains automatic recovery to FEL.

If192.168.246.0/30 already belongs to another network, do not start this image;
that subnet is compiled into this profile. No automatic subnet migration exists.
