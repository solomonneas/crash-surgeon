# crash-surgeon

Catch a fatal Linux kernel fault from outside the guest, explain it, and
(later, behind a flag) repair it live. A learning project inspired by the
"Ring -1 Kernel Surgeon" in [alesha-pro/llm.asm](https://github.com/alesha-pro/llm.asm),
rebuilt on QEMU/KVM + GDB stub so it runs on Intel hosts. Design and prior
art: [docs/design.md](docs/design.md).
Diagrams (open in a browser): [overview](docs/visuals/overview.html) and
[decisions and surgery](docs/visuals/decisions-and-surgery.html).

## Status

- **M0 done:** debug kernel (Linux 6.18.65 LTS, `tinyconfig` + DWARF5,
  `nokaslr`), busybox initramfs, `crash_mod` fault triggers, QEMU launcher
  with GDB stub and QMP, smoke tests.
- **M1 done:** `agent/surgeon.py` boots the guest paused, stops on the fatal
  path, reads the faulting `pt_regs`, decodes with Capstone, symbolizes module
  code via `lx-symbols`, reads `preempt_count`, scans the stack, and writes a
  Markdown + JSON report under `build/reports/`. Verdicts are advisory: M1
  never writes to the guest.
- **M2 done:** while the vCPUs are still halted at the breakpoint, the agent
  writes a full ELF memory dump over QMP (`dump-guest-memory`, 528 MiB in about
  0.2 s), opens it with drgn, and adds the exact faulting-context backtrace
  (unwound from `pt_regs`), the held/free state of every spinlock in the
  faulting module, task states, and the kernel log as it was *before* Linux
  printed the oops. A held lock is a second, independent `HALT_FOR_DUMP` signal.
  Dumps are deleted after analysis unless `--keep-dump`.
- **M3 done:** with `--patch`, a `PATCH_CANDIDATE` gets its bytes rewritten
  through the stub (validated with Capstone, read back after writing), then the
  saved `pt_regs` are copied into the vCPU, a hand-made `iret` from CPL0 to
  CPL0, and the guest resumes at the faulting address. `pf`, `de` and `ud` all
  print `SURVIVED`, call the patched function a second time with no fault, and
  pass a health check. `danger` is never resumed: the VM is stopped and its
  dump kept for a human.
- **Next, M4:** a model chooses the action within these gates, plus an
  evaluation set.

Not done: a full-VM rollback snapshot (`savevm` needs a writable disk image,
and this guest runs from an initramfs only). Guest uptime does not advance
while the agent holds the VM, so "uptime kept counting" proves only that there
was no reboot.

## Quick start

Needs: `qemu-system-x86_64`, `/dev/kvm`, `gdb`, static `busybox`, `cpio`,
kernel build deps (`flex`, `bison`, `libelf-dev`, `bc`).

```sh
make all          # fetch + checksum kernel, build bzImage/vmlinux, module, initramfs
make smoke        # boot once per trigger, assert the expected oops
make gdb-smoke    # stop in page_fault_oops / die and print the faulting instruction
make report T=pf # agent on one trigger (observe only), prints the report path
.venv/bin/python agent/surgeon.py --trigger pf --patch   # live surgery
make check        # M1-M3 acceptance: 5 observe-only runs + 5 --patch runs
make run          # interactive shell; try: sh -c 'echo pf > /proc/crash'
```

`make report` and `make m1` create `.venv` from `requirements.txt` on first use.

Triggers (`/proc/crash`): `pf` NULL store, `de` divide by zero, `ud` raw
`ud2`, `extable` fault fixed up by the kernel, `danger` NULL store with a
spinlock held (must never be patched). Trigger from a child shell, since an oops
kills the writing process.

## Verified hook points (Linux 6.18.65)

| Trigger | Break on | `pt_regs` in | Faulting instruction |
|---|---|---|---|
| `pf`, `danger` | `page_fault_oops(regs, error_code, address)` | `rdi` | `movl $0xdeadbeef,(%rax)` (6 bytes) |
| `de` | `die(str, regs, err)` | `rsi` | `div %ecx` (2 bytes) |
| `ud` | `die(str, regs, err)` | `rsi` | `ud2` (2 bytes) |

`extable` never reaches either function: the kernel's exception table fixes it
up and `get_user` returns `-EFAULT`.

`gdb-smoke` uses hardware breakpoints (`hbreak`) because gdb attaches before
the compressed kernel has unpacked itself over the target addresses.

## Triage rules (M1, deterministic)

`HALT_FOR_DUMP` when any of these hold at the fault: `preempt_count > 0` (lock
held or preemption off), hard IRQ, soft IRQ or NMI context, interrupts
disabled, the fault is in core kernel text, or no rule matches the instruction.
Otherwise `PATCH_CANDIDATE` with a suggested patch: NOP a faulting store,
`div` -> `xor eax,eax`, `ud2` -> NOPs. Non-kernel-mode faults are
`PASS_TO_LINUX`.

M2 adds one more: a spinlock among the faulting module's globals that drgn
reads as held in the dump.

The kernel config turns on `DEBUG_ATOMIC_SLEEP` because it selects
`PREEMPT_COUNT`. Without it, under `PREEMPT_NONE`, `spin_lock()` does not touch
`preempt_count` and the `danger` trigger looks safe to patch. On x86 the top
bit of `__preempt_count` is an inverted need-resched flag and is masked off.

## Memory dumps for drgn

`dump-guest-memory` only produces a core that drgn can open if it carries the
guest's VMCOREINFO note. That takes three pieces: `-device vmcoreinfo` on the
QEMU command line, `CONFIG_FW_CFG_SYSFS` in the guest (its fw_cfg driver hands
the note's address to QEMU), and `CONFIG_PROC_KCORE` (which selects
`VMCORE_INFO`). QEMU refuses to overwrite an existing dump file with a
"Permission denied" error, so the agent deletes any stale file at the target
path first.

## Why the hand-made `iret` is safe here, and where it would not be

At the breakpoint the CPU sits inside `page_fault_oops()` or `die()`, on the
same kernel stack, with the faulting context saved in `pt_regs`. Writing those
registers back skips everything the kernel did between the fault and the hook.
That is fine only because triage already established: kernel mode on both
sides (no `swapgs`, no stack switch), task context, `preempt_count == 0`, no
module lock held, and the fault path took no locks of its own before the hook
(for this `pf`, `do_user_addr_fault` goes straight to `page_fault_oops`
without taking `mmap_lock`). A skipped store also means that write never
happened. That is harmless for a test module and can corrupt real state, which
is why `--patch` is opt-in and observe-only stays the default.
