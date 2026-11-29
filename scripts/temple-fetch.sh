#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
dir="$root/build/temple/isos"
iso="$dir/zealos-publicdomain-bios-2026-11-24.iso"
url="https://github.com/Zeal-Operating-System/ZealOS/releases/download/latest/ZealOS-PublicDomain-BIOS-2026-11-24-03_31_53.iso"
expected="68b84926eb732320ccd30b968baefbc1c8b95bfb1246231d8f67177b5960c673"

mkdir -p "$dir"
if [[ ! -f "$iso" ]]; then
  curl --fail --location --retry 3 "$url" -o "$iso.tmp"
  mv "$iso.tmp" "$iso"
fi
observed="$(sha256sum "$iso" | cut -d ' ' -f 1)"
if [[ "$observed" != "$expected" ]]; then
  echo "ZealOS ISO SHA-256 mismatch: expected $expected, got $observed" >&2
  exit 1
fi
echo "ZealOS ISO verified: $iso"
echo "SHA-256: $observed"
