#!/bin/bash
# Run Boot-Anything without Docker, on Linux or macOS. Options are passed on; try --help.
set -euo pipefail
cd "$(dirname "$0")"

die() { echo "error: $*" >&2; exit 1; }

has() { command -v "$1" >/dev/null; }
hint() { echo "$1: $2" >&2; }

PATH="$PATH:/usr/sbin:/sbin:/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:/usr/local/sbin"
case "$(uname -s)" in
  Darwin)
    python='xcode-select --install (or brew install python)'
    dnsmasq='brew install dnsmasq'
    has bsdtar || [[ $(/usr/bin/tar --version) == *bsdtar* ]] || hint 'For ISO files' 'brew install libarchive'
    # macOS opens Windows discs with hdiutil. Its own smbd is not Samba.
    if ! has samba-dot-org-smbd || ! has pdbedit; then hint 'Only for Windows' 'brew install samba'; fi
    ;;
  Linux)
    python='sudo apt install python3'
    dnsmasq='sudo apt install dnsmasq-base'
    has ip || hint 'To find network connections' 'sudo apt install iproute2'
    has bsdtar || hint 'For ISO files' 'sudo apt install libarchive-tools'
    if ! has smbd || ! has pdbedit; then hint 'Only for Windows' 'sudo apt install samba'; fi
    has 7z || has 7zz || hint 'Only for Windows' 'sudo apt install 7zip'
    ;;
  *) die "Boot-Anything runs on Linux and macOS" ;;
esac

has dnsmasq || hint 'To answer PCs automatically' "$dnsmasq"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null || die "Python 3.9 or newer is required: $python"

exec python3 -m bootanything "$@"
