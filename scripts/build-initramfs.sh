#!/usr/bin/env bash
# Build crash_mod.ko against the debug kernel, then pack a busybox initramfs.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
ver="${KERNEL_VERSION:-6.18.65}"
kout="$root/build/kernel"
stage="$root/build/initramfs"
make -C "$root/third_party/linux-$ver" O="$kout" M="$root/guest/crash_mod" modules
rm -rf "$stage" && mkdir -p "$stage"/{bin,sbin,proc,sys,dev,usr/bin,usr/sbin}
cp "$(command -v busybox)" "$stage/bin/busybox"
file -L "$stage/bin/busybox" | grep -q 'statically linked' || { echo "busybox must be static" >&2; exit 1; }
# Relative links only: `busybox --install` would bake in absolute host paths.
for a in $("$stage/bin/busybox" --list); do
  [ "$a" = busybox ] || ln -sf busybox "$stage/bin/$a"
done
cp "$root/guest/initramfs/init" "$stage/init"
cp "$root/guest/crash_mod/crash_mod.ko" "$stage/crash_mod.ko"
(cd "$stage" && find . -print0 | cpio --null -o -H newc --quiet | gzip -9) > "$root/build/initramfs.cpio.gz"
echo "built: $root/build/initramfs.cpio.gz"
