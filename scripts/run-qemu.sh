#!/usr/bin/env bash
# Boot the guest under KVM with a GDB stub and a QMP socket.
#   GDB_PORT (default 1234)   gdb: target remote :$GDB_PORT
#   QMP_SOCK (default build/qmp.sock)
#   PAUSED=1                  start halted (-S) so a debugger can attach first
#   CMDLINE_EXTRA             e.g. "cs.test=pf"
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
gdb_port="${GDB_PORT:-1234}"
qmp="${QMP_SOCK:-$root/build/qmp.sock}"
args=(
  -machine q35,accel=kvm -cpu host -smp "${SMP:-2}" -m "${MEM:-512M}"
  -kernel "$root/build/kernel/arch/x86/boot/bzImage"
  -initrd "$root/build/initramfs.cpio.gz"
  -append "console=ttyS0 nokaslr panic=-1 quiet loglevel=7 ${CMDLINE_EXTRA:-}"
  -device vmcoreinfo
  -nographic -no-reboot
  -gdb "tcp:127.0.0.1:$gdb_port"
  -qmp "unix:$qmp,server=on,wait=off"
)
[ "${PAUSED:-0}" = 1 ] && args+=(-S)
exec qemu-system-x86_64 "${args[@]}"
