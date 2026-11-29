#!/usr/bin/env bash
# Build a small debug kernel from the pinned source tree in third_party/.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
ver="${KERNEL_VERSION:-6.18.65}"
src="$root/third_party/linux-$ver"
out="$root/build/kernel"
[ -d "$src" ] || { echo "missing $src (run scripts/fetch-kernel.sh)" >&2; exit 1; }
mkdir -p "$out"
make -C "$src" O="$out" tinyconfig >/dev/null
"$src/scripts/kconfig/merge_config.sh" -m -O "$out" "$out/.config" "$root/config/kernel.fragment" >/dev/null
make -C "$src" O="$out" olddefconfig >/dev/null
# Fail loudly if a fragment option did not stick (missing dependency).
missing=0
while IFS= read -r line; do
  case "$line" in CONFIG_*=y) grep -qx "$line" "$out/.config" || { echo "not set: $line" >&2; missing=1; } ;; esac
done < "$root/config/kernel.fragment"
[ "$missing" = 0 ] || exit 1
make -C "$src" O="$out" -j"$(nproc)" bzImage vmlinux modules scripts_gdb
echo "built: $out/arch/x86/boot/bzImage and $out/vmlinux"
