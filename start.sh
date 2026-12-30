#!/bin/bash
# Run Boot-Anything without Docker, on Linux or macOS. Options are passed on; try --help.
set -euo pipefail
cd "$(dirname "$0")"

die() { echo "error: $*" >&2; exit 1; }

case "$(uname -s)" in
  Darwin) ;;
  Linux) command -v bsdtar > /dev/null || die "bsdtar is missing. Install libarchive-tools (Debian, Ubuntu) or bsdtar (Fedora)." ;;
  *) die "Boot-Anything runs on Linux and macOS" ;;
esac

PATH="$PATH:/usr/sbin:/opt/homebrew/sbin:/usr/local/sbin"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2> /dev/null || die "Python 3.9 or newer is missing"

exec python3 -m bootanything "$@"
