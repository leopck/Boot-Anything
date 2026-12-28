#!/bin/bash
# Build iPXE with the graphical menu (UEFI x86-64) into ../bootdeck/boot/snponly.efi, and the
# matching background into ../bootdeck/boot/menu.png. Works on Linux and macOS. It needs
# rsvg-convert, python3 with Pillow, and a compiler for x86-64:
#
#   Debian, Ubuntu   sudo apt install git make gcc gcc-x86-64-linux-gnu librsvg2-bin python3-pil
#   macOS            brew install x86_64-elf-gcc librsvg && python3 -m pip install Pillow
#
#   IPXE_SOURCE=/path/to/checkout ./build.sh    keep the source between builds
set -euo pipefail
cd "$(dirname "$0")"
HERE=$PWD
OUTPUT=$HERE/../bootdeck/boot

IPXE_COMMIT=8a310fe
SOURCE=${IPXE_SOURCE:-$(mktemp -d)/ipxe}
ELF_HEADER=https://raw.githubusercontent.com/bminor/glibc/glibc-2.42/elf/elf.h

die() { echo "error: $*" >&2; exit 1; }

find_compiler() {
  local prefix
  for prefix in x86_64-linux-gnu- x86_64-elf-; do
    command -v "${prefix}gcc" > /dev/null && { echo "$prefix"; return; }
  done
  die "no compiler for x86-64 found; see the top of this script"
}

fetch_source() {
  [ -d "$SOURCE/.git" ] && return
  git clone --quiet https://github.com/ipxe/ipxe.git "$SOURCE"
  git -C "$SOURCE" checkout --quiet "$IPXE_COMMIT"
}

# macOS has no elf.h, which iPXE's own build tools need.
install_linux_headers() {
  mkdir -p "$SOURCE/host-include"
  [ "$(uname -s)" = Darwin ] || return 0
  [ -f "$SOURCE/host-include/elf.h" ] || curl -fsSL "$ELF_HEADER" -o "$SOURCE/host-include/elf.h"
  echo '#include <sys/cdefs.h>' > "$SOURCE/host-include/features.h"
}

apply_changes() {
  git -C "$SOURCE" checkout --quiet -- src
  git -C "$SOURCE" apply "$HERE/ipxe.patch"
  cp menu_gui.c "$SOURCE/src/hci/tui/"
  cp menu_gui.h "$SOURCE/src/include/ipxe/"
  python3 assets.py "$SOURCE/src/hci/tui/menu_gui_assets.h" \
    "$SOURCE/src/interface/efi/console_font.h" "$OUTPUT/menu.png"
}

compile() {
  # SPG_FLAGS= turns off stack protection: some cross-compilers reach its guard variable
  # through an absolute address, which iPXE's EFI converter rejects.
  # The old outputs go first because macOS make 3.81 mishandles rebuilding them in place.
  rm -f "$SOURCE"/src/bin-x86_64-efi/{snponly.efi*,version.*}
  make -C "$SOURCE/src" -j"$(getconf _NPROCESSORS_ONLN)" bin-x86_64-efi/snponly.efi \
    CROSS="$COMPILER" HOST_CFLAGS="-I$SOURCE/host-include" SPG_FLAGS=
}

COMPILER=$(find_compiler)
fetch_source
install_linux_headers
apply_changes
compile
# Replace in one step, so a computer that is booting never reads half a file.
cp "$SOURCE/src/bin-x86_64-efi/snponly.efi" "$OUTPUT/snponly.efi.new"
mv "$OUTPUT/snponly.efi.new" "$OUTPUT/snponly.efi"
ls -l "$OUTPUT/snponly.efi"
