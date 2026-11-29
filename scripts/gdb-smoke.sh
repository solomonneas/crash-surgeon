#!/usr/bin/env bash
# M0 check: boot paused, attach gdb, break on the fatal path for one trigger,
# and print the saved pt_regs (faulting RIP and instruction).
#   usage: scripts/gdb-smoke.sh <pf|de|ud|danger>
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
t="${1:?trigger}"
case "$t" in
  pf|danger) bp=page_fault_oops regs='$rdi' ;;
  de|ud)     bp=die             regs='$rsi' ;;
  *) echo "no fatal path for $t" >&2; exit 2 ;;
esac
port=$((20000 + RANDOM % 20000))
mkdir -p "$root/build/logs"
GDB_PORT=$port PAUSED=1 QMP_SOCK="$root/build/qmp-gdb-$t.sock" CMDLINE_EXTRA="cs.test=$t" \
  "$root/scripts/run-qemu.sh" > "$root/build/logs/gdb-$t.serial.log" 2>&1 &
qpid=$!
trap 'kill $qpid 2>/dev/null || true' EXIT
for _ in $(seq 50); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null && break; sleep 0.1; done
timeout 60 gdb -batch -nx \
  -ex 'set pagination off' \
  -ex "target remote 127.0.0.1:$port" \
  -ex "hbreak $bp" \
  -ex 'continue' \
  -ex 'echo \n=== stopped on fatal path\n' \
  -ex 'bt 6' \
  -ex "set \$r = (struct pt_regs *)$regs" \
  -ex 'printf "faulting rip=%#lx rsp=%#lx rflags=%#lx cs=%#lx\n", $r->ip, $r->sp, $r->flags, $r->cs' \
  -ex 'x/2i $r->ip' \
  -ex 'x/16xb $r->ip' \
  "$root/build/kernel/vmlinux"
