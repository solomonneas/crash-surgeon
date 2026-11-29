#!/usr/bin/env bash
# Download and checksum-verify the pinned kernel source.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
ver="${KERNEL_VERSION:-6.18.65}"
major="${ver%%.*}"
cd "$root/third_party" 2>/dev/null || { mkdir -p "$root/third_party"; cd "$root/third_party"; }
[ -d "linux-$ver" ] && { echo "linux-$ver already present"; exit 0; }
base="https://cdn.kernel.org/pub/linux/kernel/v$major.x"
curl -fsSLO "$base/linux-$ver.tar.xz"
curl -fsSLO "$base/sha256sums.asc"
grep " linux-$ver.tar.xz\$" sha256sums.asc | sha256sum -c -
tar xf "linux-$ver.tar.xz"
