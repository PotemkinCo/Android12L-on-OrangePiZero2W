#!/usr/bin/env bash
# Actions-only native tools; run after build-ncm-ep0-native.sh. No USB access.
set -euo pipefail
task_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$task_root"
task_output="$task_root/tools/native/$(uname -s)-$(uname -m)"
task_dtc="$task_root/build/host-dtc"
task_prefix="$task_root/build/ncm-libusb-install"
mkdir -p "$task_dtc"
curl -fLsS --retry 3 --connect-timeout 15 --max-time 180 \
  https://www.kernel.org/pub/software/utils/dtc/dtc-1.7.2.tar.gz \
  -o "$task_output/dtc-1.7.2.tar.gz"
python3 - "$task_output/dtc-1.7.2.tar.gz" <<'PY'
import hashlib,sys
from pathlib import Path
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() != 'f200e5ebd7afd20d4b3804a3085af0870fcf3c194f8d7f0f6985cf8bbb4ac0f4':
    raise SystemExit('dtc source checksum mismatch')
PY
tar xzf "$task_output/dtc-1.7.2.tar.gz" --strip-components=1 -C "$task_dtc"
# Keep dtc's warning set except GCC's -Wsuggest-attribute=format.
task_dtc_warnings='-Wall -Wpointer-arith -Wcast-qual -Wnested-externs -Wsign-compare -Wstrict-prototypes -Wmissing-prototypes -Wredundant-decls -Wshadow -Wwrite-strings'
make -C "$task_dtc" NO_PYTHON=1 NO_YAML=1 "WARNINGS=$task_dtc_warnings" libfdt/libfdt.a
export PKG_CONFIG_PATH="$task_prefix/lib/pkgconfig"
task_usb_cflags=$(pkg-config --cflags libusb-1.0)
task_usb_libs=$(pkg-config --libs --static libusb-1.0)
# zlib is supplied by the OS; libusb and libfdt are linked statically.
make -B -C tools/sunxi-tools-source CC="${CC:-cc}" CFLAGS=-O2 \
  LIBUSB_CFLAGS="$task_usb_cflags" LIBUSB_LIBS="$task_usb_libs" \
  LIBFDT_CFLAGS="-I$task_dtc/libfdt" LIBFDT_LIBS="$task_dtc/libfdt/libfdt.a" \
  ZLIB_CFLAGS= ZLIB_LIBS=-lz sunxi-fel
cp tools/sunxi-tools-source/sunxi-fel "$task_output/sunxi-fel"
read -r -a task_cflags <<< "$task_usb_cflags"
read -r -a task_libs <<< "$task_usb_libs"
for task_program in catch-fel read-spi-usb; do
  "${CC:-cc}" -std=c11 -O2 -Wall -Wextra "${task_cflags[@]}" \
    "tools/$task_program.c" "${task_libs[@]}" -o "$task_output/$task_program"
done
cp "$task_dtc/libfdt/libfdt.a" "$task_output/"
cp "$task_dtc/README.license" "$task_output/libfdt-LICENSE"
cat > "$task_output/REBUILD-HOST.txt" <<'EOF'
Sources: ../../sunxi-tools-source, ../../catch-fel.c, ../../read-spi-usb.c.
libusb-1.0.29.tar.bz2, libusb-COPYING and libusb-1.0.a are included (LGPL-2.1-or-later).
dtc-1.7.2.tar.gz contains libfdt sources/licenses; libfdt.a is included.
To replace libusb, extract its source, configure --disable-shared --enable-static
--disable-udev --prefix=/your/prefix, then make and make install.
Extract dtc and run make NO_PYTHON=1 NO_YAML=1 WARNINGS=-Wall libfdt/libfdt.a.
Set PKG_CONFIG_PATH=/your/prefix/lib/pkgconfig. In ../../sunxi-tools-source run:
make -B LIBUSB_CFLAGS="$(pkg-config --cflags libusb-1.0)" LIBUSB_LIBS="$(pkg-config --libs --static libusb-1.0)" LIBFDT_CFLAGS=-I/path/to/dtc/libfdt LIBFDT_LIBS=/path/to/dtc/libfdt/libfdt.a ZLIB_CFLAGS= ZLIB_LIBS=-lz sunxi-fel
For each of catch-fel and read-spi-usb, in ../.. run:
cc -std=c11 -O2 $(pkg-config --cflags libusb-1.0) PROGRAM.c $(pkg-config --libs --static libusb-1.0) -o PROGRAM
These instructions permit relinking all bundled host tools against a modified libusb.
EOF
for task_program in sunxi-fel catch-fel read-spi-usb; do
  chmod 755 "$task_output/$task_program"
  if [[ $(uname -s) == Darwin ]]; then
    task_deps=$(otool -L "$task_output/$task_program")
    if [[ "$task_deps" == *libusb*.dylib* || "$task_deps" == *libfdt*.dylib* || "$task_deps" == */opt/homebrew/* || "$task_deps" == */usr/local/* ]]; then
      printf '%s\n' "$task_deps" >&2; exit 1
    fi
  else
    task_deps=$(ldd "$task_output/$task_program")
    if [[ "$task_deps" == *libusb* || "$task_deps" == *libfdt* ]]; then
      printf '%s\n' "$task_deps" >&2; exit 1
    fi
  fi
done
"$task_output/sunxi-fel" --help
