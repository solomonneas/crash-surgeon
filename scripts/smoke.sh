#!/usr/bin/env bash
# M0 acceptance: every trigger produces the expected kernel reaction on serial,
# PID 1 survives the oops, and nothing claims to have survived (no repair yet).
set -uo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
mkdir -p "$root/build/logs"
declare -A expect=(
  [pf]='BUG: kernel NULL pointer dereference'
  [de]='Oops: divide error'
  [ud]='Oops: invalid opcode'
  [extable]='extable handled natively rc=-14'
  [danger]='RIP: 0010:crash_danger'
)
fail=0
for t in pf de ud extable danger; do
  log="$root/build/logs/$t.log"
  GDB_PORT=$((20000 + RANDOM % 20000)) QMP_SOCK="$root/build/qmp-$t.sock" CMDLINE_EXTRA="cs.test=$t" \
    timeout 60 "$root/scripts/run-qemu.sh" > "$log" 2>&1
  ok=1
  grep -aqF "${expect[$t]}" "$log" || ok=0
  grep -aqx 'cs: done' <(tr -d '\r' < "$log") || ok=0
  grep -aq 'SURVIVED' "$log" && ok=0
  if [ "$ok" = 1 ]; then echo "PASS $t"; else echo "FAIL $t (see $log)"; fail=1; fi
done
exit $fail
