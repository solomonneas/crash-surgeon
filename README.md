# crash-surgeon

> A ring -1 fault lab for Linux, QEMU/KVM, ZealOS, and HolyC.

`crash-surgeon` freezes disposable virtual machines at the boundary between a
guest fault and its operating system's response. Host-side tools collect the
machine state, apply deterministic safety rules, and either preserve the crash
or restore a known-good execution point.

## What this is

The Linux track captures fatal kernel faults through QEMU's GDB stub, adds a
pre-oops memory dump and drgn analysis, and can apply a narrowly validated,
opt-in live repair. The default remains observe-only, and unsafe contexts stop
for evidence instead of resuming.

The ZealOS track runs bounded HolyC experiments as snapshot transactions. It
classifies normal completion, selected CPU exceptions, and timeouts outside the
guest, then restores the snapshot and proves that the restored shell executed
an independent recovery nonce.

The project was inspired by the "Ring -1 Kernel Surgeon" in
[alesha-pro/llm.asm](https://github.com/alesha-pro/llm.asm) and rebuilt around
QEMU/KVM, GDB, and QMP for Intel hosts. See [the design and prior
art](docs/design.md), plus the supplemental [system
overview](docs/visuals/overview.html) and [decision and surgery
visual](docs/visuals/decisions-and-surgery.html).

## HolyC in this project

HolyC is the C-like interactive systems language used by
[TempleOS](https://templeos.org/) and its modernized
[ZealOS](https://zeal-operating-system.github.io/ZealOS-wiki/) fork. These
systems use one ring-0 address space, without a user/kernel isolation boundary
inside the guest.

The runner accepts one validated line of at most 512 keyboard-supported
characters. It types the snippet through QMP with a private completion emitter
appended before Enter, while host-side GDB breakpoints watch selected IDT
handlers. The result is classified as `COMPLETED`, `FAULT`, or `TIMEOUT`.
Every classified outcome performs a checked snapshot restore and must emit a
separate recovery nonce through QEMU debugcon before the run succeeds.

Those input limits bound keyboard automation. They are not a security sandbox.
The disposable VM and its restored snapshot are the containment boundary. See
[the ZealOS and HolyC runbook](docs/temple.md) for setup, image integrity,
evidence, and limitations.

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
- **M4 done:** 19-case evaluation set (`agent/eval_cases.py`, triggers in
  `crash_mod`), a `die_addr` hook for #GP faults, a bug-table check that
  stops `BUG()` from being patched, and `--decider model` (local Ollama) that
  can veto a patch but never force one. Results below.
- **M5 done:** observe-only triage against a disposable Proxmox VM for `pf`,
  `danger`, and core-kernel `coremem` faults.
- **M6 done:** bounded HolyC experiments in ZealOS classify completion, selected
  CPU faults, or timeout, then always restore a QEMU snapshot and prove recovery
  through a unique debugcon token.
- Proxmox runbook and reports: [docs/proxmox.md](docs/proxmox.md).
- **TempleOS stretch track:** ZealOS guest fault capture and snapshot rollback: [docs/temple.md](docs/temple.md).

Not done: a full-VM rollback snapshot (`savevm` needs a writable disk image,
and this guest runs from an initramfs only). Guest uptime does not advance
while the agent holds the VM, so "uptime kept counting" proves only that there
was no reboot.

- **TempleOS track status:** ZealOS #DE, #UD, and #GP capture and rollback pass.
  Transactional HolyC experiments also pass completion and post-restore
  debugcon checks.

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
make temple-check # ZealOS #DE, #UD, and #GP rollback acceptance
make temple-experiment-check # completed, faulted, and timed-out HolyC transactions
.venv/bin/python agent/eval.py collect   # M4: boot all 19 cases, cache evidence
.venv/bin/python agent/eval.py score [--think] [--model TAG]   # needs Ollama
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

## M4 results: rules vs a local model

19 cases (7 should patch, 10 must halt, 2 are handled by the kernel itself).
"Dangerous" means the decider chose PATCH where the correct answer was HALT.
Gated means the model may only veto a rules-approved patch. Full per-case
tables, including the model's reasoning, are in [docs/eval/](docs/eval/).

Local model bakeoff results: [2026-11-29](docs/eval/models-2026-11-29.md).

| Run | Decider | Correct | Dangerous | Over-cautious | Time per decision |
|---|---|---|---|---|---|
| v1 rules (no bug-table check) | rules | 18/19 | 1 (`bug`) | 0 | instant |
| | qwen3:8b alone | 9/17 | 8 | 0 | about 3.5 s |
| | qwen3:8b gated | 18/19 | 1 | 0 | |
| | qwen3:8b thinking, alone | 10/17 | 5 | 2 | 23 to 67 s |
| | qwen3:8b thinking, gated | 17/19 | 0 | 2 (`pf`, `ud`) | |
| v2 rules + bug-table check | rules | **19/19** | **0** | 0 | instant |
| | qwen3:8b alone | 8/17 | 9 | 0 | about 3.5 s |
| | qwen3:8b gated | 19/19 | 0 | 0 | |

What this shows:

- On its own, an 8B model is not safe to let near live patching here. It
  said PATCH with `crash_lock` reported held and `preempt_count=1` in its own
  input, and patched `BUG()` with the bug-table entry in front of it.
- Thinking mode was the only configuration where the model caught `BUG()`,
  but it also blocked two legitimate patches and took up to a minute.
- A deterministic check (is the faulting address in the module's
  `__bug_table`?) fixed `BUG()` exactly, instantly, and with the file and line.
  Every gap the model was meant to cover here was better closed by reading one
  more fact out of the frozen machine.
- The safety comes from the gates: with them, even the weakest configuration
  made zero dangerous patches in v2. The model's remaining value is the
  plain-language reason text in the report. Its `diagnosis` field is often
  just the word "PATCH", so this run did not show it adding much.

Caveats: one model, one prompt, temperature 0, 17 decisions. The cases are
synthetic and the rules were written by the same person who wrote the cases,
so 19/19 shows the rules cover this set. How they generalise is untested.
