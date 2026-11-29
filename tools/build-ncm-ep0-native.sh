#!/usr/bin/env bash
# Actions-only, self-contained helper build. Never accesses USB or installs host packages.
set -euo pipefail
task_root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$task_root"
task_source="$task_root/build/ncm-libusb-src"
task_prefix="$task_root/build/ncm-libusb-install"
task_output="$task_root/tools/native/$(uname -s)-$(uname -m)"
mkdir -p "$task_source" "$task_output"
curl -fLsS --retry 3 --connect-timeout 15 --max-time 180 \
  https://github.com/libusb/libusb/releases/download/v1.0.29/libusb-1.0.29.tar.bz2 \
  -o "$task_output/libusb-1.0.29.tar.bz2"
python3 - "$task_output/libusb-1.0.29.tar.bz2" <<'PY'
import hashlib,sys
from pathlib import Path
if hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest() != '5977fc950f8d1395ccea9bd48c06b3f808fd3c2c961b44b0c2e6e29fc3a70a85':
    raise SystemExit('libusb source checksum mismatch')
PY
tar xjf "$task_output/libusb-1.0.29.tar.bz2" --strip-components=1 -C "$task_source"
(cd "$task_source" && ./configure --prefix="$task_prefix" --disable-shared --enable-static --disable-udev && make -j3 && make install)
export PKG_CONFIG_PATH="$task_prefix/lib/pkgconfig"
read -r -a task_cflags <<< "$(pkg-config --cflags libusb-1.0)"
read -r -a task_libs <<< "$(pkg-config --libs --static libusb-1.0)"
"${CC:-cc}" -std=c11 -O2 -Wall -Wextra -Werror "${task_cflags[@]}" \
  -c tools/ncm-ep0.c -o "$task_output/ncm-ep0.o"
"${CC:-cc}" "$task_output/ncm-ep0.o" "${task_libs[@]}" -o "$task_output/ncm-ep0"
cp "$task_prefix/lib/libusb-1.0.a" "$task_output/"
cp "$task_source/COPYING" "$task_output/libusb-COPYING"
cp tools/ncm-ep0.c "$task_output/"
printf '%s\n' "${task_libs[*]}" | sed "s|-L$task_prefix/lib||g; s|-lusb-1.0|libusb-1.0.a|g" > "$task_output/relink-flags.txt"
printf '%s\n' 'Relink: cc ncm-ep0.o $(cat relink-flags.txt) -o ncm-ep0' \
  'Rebuild object: cc -std=c11 -O2 -I libusb-source/libusb -c ncm-ep0.c -o ncm-ep0.o' \
  'Extract libusb-1.0.29.tar.bz2, configure --disable-shared --enable-static --disable-udev, make; replace libusb-1.0.a with .libs/libusb-1.0.a.' \
  'libusb is LGPL-2.1-or-later; source, license, static library and relinkable helper object are included.' \
  > "$task_output/RELINK.txt"
"$task_output/ncm-ep0" --probe
if [[ $(uname -s) == Darwin ]]; then
  if otool -L "$task_output/ncm-ep0" | grep -q 'libusb.*dylib'; then exit 1; fi
else
  if ldd "$task_output/ncm-ep0" | grep -q libusb; then exit 1; fi
fi
