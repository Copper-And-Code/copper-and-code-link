#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Fetch the companion's third-party sources at pinned revisions into third_party/ (not in git)
# and apply this repo's patches.
#   scripts/setup-deps.sh        (again: checks the revisions, changes nothing)
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p third_party

# path url revision: a shallow fetch of exactly that commit; refuses a different checkout
fetch() {
    local path="$1" url="$2" rev="$3"
    if [[ ! -d "$path/.git" ]]; then
        git init -q "$path"
        git -C "$path" remote add origin "$url"
        git -C "$path" fetch -q --depth 1 origin "$rev"
        git -C "$path" checkout -q --detach FETCH_HEAD
    fi
    [[ "$(git -C "$path" rev-parse HEAD)" == "$rev" ]] || {
        echo "$path is not at $rev: refusing to touch it" >&2; exit 1; }
}

# apply a patch once (already applied: skipped)
apply() {
    local dir="$1" patch="$2"
    if git -C "$dir" apply --reverse --check "$patch" 2>/dev/null; then return; fi
    git -C "$dir" apply --check "$patch"
    git -C "$dir" apply "$patch"
    echo "patched $dir: $(basename "$patch")"
}

SDK=third_party/pico-sdk
fetch $SDK https://github.com/raspberrypi/pico-sdk.git 98a542c1a62fb549ffb5d66a3e5892b06276b670  # 2.3.0
# the SDK's own pins of its submodules (BTstack v1.6.2, lwIP 2.2.1, ...)
for m in lib/btstack lib/cyw43-driver lib/lwip lib/tinyusb lib/mbedtls; do
    rev=$(git -C $SDK ls-tree HEAD "$m" | awk '{print $3}')
    name=$(git -C $SDK config -f .gitmodules --get-regexp '\.path$' | awk -v p="$m" '$2 == p {print $1}')
    url=$(git -C $SDK config -f .gitmodules --get "${name%.path}.url")
    fetch "$SDK/$m" "$url" "$rev"
done
fetch third_party/bluepad32 https://github.com/ricardoquesada/bluepad32.git 80d6314e46f871719fbb4b721a2cc02227c4f369  # 5.0.0-beta0

# Bluepad32's own copy of BTstack (its submodule) is not fetched: the companion builds the SDK's.
# Bluepad32: the keyboard gets 120 s for the PIN
for p in patches/bluepad32/*.patch; do apply third_party/bluepad32 "$PWD/$p"; done
echo "third_party ready: pico-sdk $(git -C $SDK describe --tags 2>/dev/null || echo 98a542c), bluepad32 80d6314"
