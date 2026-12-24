#!/bin/sh
set -eu
dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
src=$(mktemp -d)
trap 'rm -rf "$src"' EXIT
rev=6a511b1ca911f40e4c12b5dfe523c1b5d2410b4f
git -C "$src" init -q
git -C "$src" fetch --depth=1 https://github.com/rmyndharis/OpenWA.git "$rev"
git -C "$src" checkout -q --detach FETCH_HEAD
test "$(git -C "$src" rev-parse HEAD)" = "$rev"
git -C "$src" apply "$dir/session-encryption.patch"
docker build -t httpphone-openwa:0.36.0-encrypted "$src"
