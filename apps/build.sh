#!/bin/bash
# Build the apps that start from the boot menu without an operating system, as UEFI programs for
# x86-64, into ../bootanything/boot/apps/NAME.efi. Works on Linux and macOS, and needs python3, make and a compiler for
# x86-64:
#
#   Debian, Ubuntu   sudo apt install make gcc   (on Arm: gcc-x86-64-linux-gnu)
#   macOS            brew install x86_64-elf-gcc
#
#   ./build.sh               every app
#   ./build.sh doom gameboy  only these
#
# An app is a folder here with C files. Its files and those in common/ are built with the platform
# in platform/. A folder can have an app.conf, which build.sh reads with bash before building, to
# set SOURCES and APP_CFLAGS itself and to fetch code with fetch_source.
set -euo pipefail
cd "$(dirname "$0")"
BUILD=build
OUTPUT=../bootanything/boot/apps

die() { echo "error: $*" >&2; exit 1; }

find_compiler() {
  if [ "$(uname -s)-$(uname -m)" = Linux-x86_64 ] && command -v gcc > /dev/null; then
    echo ""
    return
  fi
  local prefix
  for prefix in x86_64-linux-gnu- x86_64-elf-; do
    command -v "${prefix}gcc" > /dev/null && { echo "$prefix"; return; }
  done
  die "no compiler for x86-64 found; see the top of this script"
}

check_sha256() {
  python3 -c 'import hashlib, sys; sys.exit(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest() != sys.argv[2])' \
    "$1" "$2" || die "$1 does not match its checksum; delete it and try again"
}

# fetch_source NAME URL SHA256 [PATCH]: downloads a .tar.gz once, checks it, unpacks it, applies
# the patch, and sets SOURCE_FOLDER to where it is. A changed patch gets a new folder.
fetch_source() {
  local name=$1 url=$2 checksum=$3 patch=${4:-}
  local archive=$BUILD/src/$name.tar.gz
  local folder=$BUILD/src/$name
  [ -n "$patch" ] && folder=$folder-$(python3 -c 'import hashlib, sys; print(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest()[:12])' "$patch")
  # shellcheck disable=SC2034 # For the app.conf that calls this.
  SOURCE_FOLDER=$folder
  [ -d "$folder" ] && return
  mkdir -p "$BUILD/src"
  if [ ! -f "$archive" ]; then
    curl -fsSL "$url" -o "$archive.part"
    mv "$archive.part" "$archive"
  fi
  check_sha256 "$archive" "$checksum"
  rm -rf "$folder.new"
  mkdir -p "$folder.new"
  tar -xzf "$archive" -C "$folder.new" --strip-components 1
  [ -z "$patch" ] || patch -s -d "$folder.new" -p1 < "$patch"
  mv "$folder.new" "$folder"
}

all_apps() {
  local folder
  for folder in */; do
    folder=${folder%/}
    case $folder in platform|common|host|"$BUILD") continue ;; esac
    if [ -f "$folder/app.conf" ] || compgen -G "$folder/*.c" > /dev/null; then
      echo "$folder"
    fi
  done
}

# In a subshell, so that one app's settings never reach the next.
build_app() (
  local app=$1
  [ -d "$app" ] || die "there is no app called $app"
  shopt -s nullglob
  local files=("$app"/*.c common/*.c)
  shopt -u nullglob
  SOURCES="${files[*]}"
  APP_CFLAGS="-I$app -Icommon"
  if [ -f "$app/app.conf" ]; then
    # shellcheck source=/dev/null
    . "$app/app.conf"
  fi
  make --no-print-directory -f platform/app.mk -j"$(getconf _NPROCESSORS_ONLN)" \
    APP="$app" SOURCES="$SOURCES" APP_CFLAGS="$APP_CFLAGS" CROSS="$COMPILER" BUILD="$BUILD"
  mkdir -p "$OUTPUT"
  cp "$BUILD/$app.efi" "$OUTPUT/"
  ls -l "$OUTPUT/$app.efi"
)

COMPILER=$(find_compiler)
mkdir -p "$BUILD"
echo '*' > "$BUILD/.gitignore"
if [ $# -eq 0 ]; then
  # shellcheck disable=SC2046 # One argument for each app; their folders have no spaces.
  set -- $(all_apps)
fi
for app in "$@"; do
  build_app "${app%/}"
done
