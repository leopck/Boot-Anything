#!/bin/bash
# Pass a release folder with the archive, install.sh and SHA256SUMS.
set -euo pipefail
work=$(mktemp -d)
export HOME="$work/home" BOOT_ANYTHING_PORT=18124
unset BOOT_ANYTHING_KEY BOOT_ANYTHING_DATA
site=http://127.0.0.1:18123
server=http://127.0.0.1:$BOOT_ANYTHING_PORT
app=$HOME/.boot-anything
mkdir "$HOME" "$work/site"

cleanup() {
    if [[ -n ${pid:-} ]]; then kill "$pid" || true; fi
    if [[ -n ${http:-} ]]; then kill "$http" || true; fi
    wait
    rm -rf "$work"
}
trap cleanup EXIT

start() {
    curl -fsSL "$site/install.sh" | bash >"$work/log" &
    pid=$!
    curl -fsS --retry 5 --retry-connrefused "$server/health" >"$work/health"
    grep -qx ok "$work/health"
    grep -Fq "?key=$(cat "$app/data/key")" "$work/log"
    curl -fsSL -c "$work/cookies" "$server/?key=$(cat "$app/data/key")" >"$work/page"
    cmp "$work/page" "$app/bootanything/web/index.html"
    kill "$pid"
    wait "$pid"
    unset pid
}

cp "$1/boot-anything.tar.gz" "$1/SHA256SUMS" "$work/site"
sed "s|https://github.com/leopck/Boot-Anything/releases/latest/download|$site|" "$1/install.sh" >"$work/site/install.sh"
python3 -m http.server 18123 --bind 127.0.0.1 --directory "$work/site" >"$work/http.log" 2>&1 &
http=$!
curl -fsS --retry 5 --retry-connrefused "$site/install.sh" >"$work/installer"

# Lose just the closing brace. Even the installation directory must not exist.
sed '$d' "$work/installer" >"$work/site/install.sh"
if curl -fsSL "$site/install.sh" | bash -s -- --version 2>"$work/error"; then exit 1; fi
test ! -e "$app"
cp "$work/installer" "$work/site/install.sh"
start
cp "$app/data/key" "$work/key"
touch "$app/bootanything/obsolete" "$app/data/keep"

printf '%064d  boot-anything.tar.gz\n' 0 >"$work/site/SHA256SUMS"
if curl -fsSL "$site/install.sh" | bash -s -- --version 2>"$work/error"; then exit 1; fi
grep -q 'SHA-256 mismatch' "$work/error"
test -f "$app/bootanything/obsolete"
cp "$1/SHA256SUMS" "$work/site"
start
test ! -e "$app/bootanything/obsolete"
test -f "$app/data/keep"
cmp "$work/key" "$app/data/key"
rm -rf "$HOME/.boot-anything"
test ! -e "$app"
