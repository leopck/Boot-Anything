#!/bin/bash
# Bash must see the closing brace before it can run any of a piped download.
{
    set -euo pipefail
    release=https://github.com/leopck/Boot-Anything/releases/latest/download
    folder=${HOME:?}/.boot-anything
    mkdir -p "$folder"
    cd "$folder"
    stage=$(mktemp -d "$folder/.install.XXXXXXXX")
    trap 'rm -rf "$stage"' EXIT

    (
        cd "$stage"
        file=boot-anything.tar.gz
        curl -fsSL "$release/$file" -o "$file"
        curl -fsSL "$release/SHA256SUMS" -o SHA256SUMS
        if command -v sha256sum >/dev/null; then
            sum=$(sha256sum "$file")
        else
            sum=$(shasum -a 256 "$file")
        fi
        if ! grep -Fxq "$sum" SHA256SUMS; then
            echo 'Boot-Anything: SHA-256 mismatch. Nothing was installed.' >&2
            exit 1
        fi
        tar -xzf "$file"
    )

    # Replace the whole package so files removed in a new release disappear too.
    if [[ -d bootanything ]]; then mv bootanything "$stage/previous"; fi
    mv "$stage/bootanything" "$stage/start.sh" "$stage/LICENSE" .
    rm -rf "$stage"
    trap - EXIT

    # Network boot may ask for a password later. The pipe is not a terminal.
    if [[ -t 1 ]] && ( : </dev/tty ) 2>/dev/null; then exec </dev/tty; fi
    exec ./start.sh "$@"
}
