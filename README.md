# crash-surgeon

> A ring -1 fault lab for Linux, QEMU/KVM, ZealOS, and HolyC.

`crash-surgeon` freezes disposable virtual machines at the boundary between a
guest fault and its operating system's response. Host-side tools collect the
machine state, apply deterministic safety rules, and either preserve the crash
or restore a known-good execution point.

## What this is

The Linux track captures fatal kernel faults through QEMU's GDB stub, adds a
pre-oops memory dump and drgn analysis, and can apply a narrowly validated,
opt-in live repair. The default remains observe-only: it records the verdict,
detaches, and lets Linux continue without a guest write. With `--patch`, a
`HALT_FOR_DUMP` verdict instead preserves evidence and stops the VM.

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
The QEMU VM is the experiment boundary. Snapshot restoration is the rollback
mechanism. Neither makes arbitrary HolyC safe to run. See [the ZealOS and HolyC
runbook](docs/temple.md) for setup, image integrity, evidence, and limitations.

## Architecture and trust boundaries

The control plane stays on the trusted host. Both guests are disposable, and
the host observes or restores them through QEMU interfaces instead of relying
on a damaged guest to diagnose itself.

```mermaid
flowchart LR
    subgraph Host["Trusted host control"]
        direction TB
        Surgeon["agent/surgeon.py<br/>Linux controller"]
        Temple["agent/temple.py<br/>ZealOS controller"]
        Gates["Deterministic<br/>safety gates"]
        Drgn["drgn<br/>memory analysis"]
        Reports[("Markdown, JSON,<br/>logs, and screenshots")]
    end

    subgraph Hypervisor["QEMU/KVM control boundary"]
        direction TB
        GDB["GDB stub"]
        QMP["QMP monitor"]
        Dump["dump-guest-memory"]
        Snap["checked<br/>savevm / loadvm"]
        Debugcon["debugcon<br/>I/O port 0xE9"]
    end

    subgraph Guests["UNTRUSTED AND DISPOSABLE GUEST STATE"]
        direction TB
        subgraph Linux["Linux guest"]
            CrashMod["crash_mod<br/>fault triggers"]
            Kernel["fatal kernel paths<br/>and pt_regs"]
            Memory["RAM, locks,<br/>tasks, and printk"]
        end
        subgraph ZealOS["ZealOS guest"]
            HolyC["HolyC shell<br/>single ring-0 space"]
            IDT["selected IDT<br/>exception handlers"]
            Disk["qcow2 state"]
        end
    end

    CrashMod -->|"CPU exception"| Kernel
    HolyC -->|"CPU exception"| IDT
    Surgeon -->|"read registers and memory<br/>write approved patch"| GDB
    Temple -->|"read IDT and stop<br/>at hardware breakpoints"| GDB
    GDB <--> Kernel
    GDB <--> IDT
    Surgeon -->|"dump-guest-memory"| QMP
    Temple -->|"keyboard, lifecycle,<br/>screenshots, snapshots"| QMP
    QMP --> Dump
    QMP --> Snap
    Dump --> Drgn
    Memory -. "ELF memory image" .-> Dump
    Snap <--> Disk
    Drgn --> Gates
    GDB --> Gates
    Gates --> Surgeon
    HolyC -->|"DONE / OK nonce"| Debugcon
    Debugcon --> Temple
    Surgeon --> Reports
    Temple --> Reports

    style Guests stroke:#d73a49,stroke-width:3px,stroke-dasharray:8 5
    style Host stroke:#2ea043,stroke-width:2px
```

## Linux crash-surgery decision flow

Deterministic evidence decides whether a fault may proceed toward repair. A
local model can make an approved candidate more conservative, but it cannot
turn a rejected case into a patch.

```mermaid
flowchart TD
    Start(["Fault trigger or handled exception"])
    Hook{"Fatal hook reached?"}
    Handled["Guest handles exception<br/>No surgeon intervention"]
    Frozen["vCPUs frozen at<br/>page_fault_oops / die / panic"]
    Registers{"pt_regs available?"}
    Evidence["Capture pt_regs, instruction,<br/>context, and stack through GDB"]
    Dump{"Dump enabled and succeeds?"}
    Optional["Optional dump and drgn evidence:<br/>locks, BUG table, tasks, and printk"]
    KernelMode{"Kernel mode?"}
    Pass["PASS_TO_LINUX"]
    Atomic{"IRQ, NMI, atomic context,<br/>preemption off, or IF cleared?"}
    Lock{"drgn reports a held<br/>module lock, if available?"}
    Core{"Fault in core kernel text?"}
    Bug{"drgn reports a BUG table<br/>entry, if available?"}
    Supported{"Supported repair passes<br/>Capstone validation?"}
    Halt["HALT_FOR_DUMP"]
    Rules["Rules approve<br/>PATCH_CANDIDATE"]
    Model{"Optional model enabled?"}
    ModelAction{"Model action?"}
    Candidate["PATCH_CANDIDATE<br/>still rules-approved"]
    HaltMode{"--patch supplied?"}
    CandidateMode{"--patch supplied?"}
    Observe["Observe-only: resume without mutation<br/>after detach, then report"]
    Native["Resume Linux without mutation"]
    Freeze["Stop VM and preserve evidence"]
    Write["Write proposed bytes<br/>Read back exact bytes"]
    Resume["Restore saved vCPU register state<br/>Resume at repaired RIP and check health"]

    Start --> Hook
    Hook -->|"No, fixed up or handled"| Handled
    Hook -->|"Yes"| Frozen
    Frozen --> Registers
    Registers -->|"No: panic hook"| Halt
    Registers -->|"Yes"| Evidence
    Evidence --> Dump
    Dump -->|"Yes"| Optional
    Dump -->|"No or --no-dump"| KernelMode
    Optional --> KernelMode
    KernelMode -->|"No"| Pass
    KernelMode -->|"Yes"| Atomic
    Atomic -->|"Yes"| Halt
    Atomic -->|"No"| Lock
    Lock -->|"Yes"| Halt
    Lock -->|"No"| Core
    Core -->|"Yes"| Halt
    Core -->|"No"| Bug
    Bug -->|"Yes"| Halt
    Bug -->|"No"| Supported
    Supported -->|"No"| Halt
    Supported -->|"Yes"| Rules
    Rules --> Model
    Model -->|"No"| Candidate
    Model -->|"Yes"| ModelAction
    ModelAction -->|"PATCH"| Candidate
    ModelAction -->|"PASS_TO_LINUX"| Pass
    ModelAction -->|"HALT_FOR_DUMP"| Halt
    Pass --> Native
    Halt --> HaltMode
    HaltMode -->|"No"| Observe
    HaltMode -->|"Yes"| Freeze
    Candidate --> CandidateMode
    CandidateMode -->|"No"| Observe
    CandidateMode -->|"Yes"| Write
    Write --> Resume
```

## Linux live-repair sequence

The live path keeps the vCPUs frozen until evidence and policy agree. The
observe-only path performs the same capture work without writing to the guest.

```mermaid
sequenceDiagram
    autonumber
    participant Guest as Linux guest
    participant QEMU as QEMU/KVM
    participant GDB as GDB stub
    participant Surgeon as surgeon.py
    participant QMP as QMP
    participant drgn as drgn

    Guest->>QEMU: Execute crash_mod trigger
    QEMU-->>GDB: Hardware breakpoint at fatal hook
    GDB-->>Surgeon: Stopped vCPU and saved pt_regs
    Surgeon->>GDB: Read registers, stack, instruction, and context
    opt Dump enabled and succeeds
        Surgeon->>QMP: dump-guest-memory before Linux prints the oops
        QMP-->>drgn: ELF memory image with VMCOREINFO
        drgn-->>Surgeon: Backtrace, locks, tasks, and printk evidence
    end
    Surgeon->>Surgeon: Apply deterministic safety gates
    opt Rules find a supported repair
        Surgeon->>Surgeon: Capstone validates candidate bytes
        opt Model decider enabled
            Surgeon->>Surgeon: Model may veto, never authorize
        end
    end

    alt Observe-only run
        Surgeon->>GDB: Detach and resume without mutation
        Guest-->>Surgeon: Native Linux oops for comparison
        Surgeon->>Surgeon: Write Markdown and JSON report
    else --patch and HALT_FOR_DUMP
        Surgeon->>Surgeon: HALT_FOR_DUMP and preserve evidence
        Surgeon->>QEMU: Terminate launched VM without resume
    else --patch and PASS_TO_LINUX
        Surgeon->>GDB: Detach and resume without mutation
    else --patch and PATCH_CANDIDATE
        Surgeon->>GDB: Write proposed instruction bytes
        GDB-->>Surgeon: Read back exact bytes
        Surgeon->>GDB: Restore saved vCPU register state
        GDB->>Guest: Resume at repaired instruction
        Guest-->>Surgeon: SURVIVED and second-call health check
    end
```

## ZealOS and HolyC transaction lifecycle

The HolyC track treats each experiment as a transaction. Once a snapshot has
been saved, classification and internal errors converge on the same checked
rollback path before any recovery claim is accepted.

```mermaid
stateDiagram-v2
    [*] --> Validate
    Validate: Validate one line, length,
    Validate: keyboard characters, and timeout
    Validate --> Rejected: Invalid input
    Validate --> Boot: Valid input
    Rejected --> [*]: Exit nonzero before QEMU

    Boot --> Arm
    Arm: Read IDT through GDB
    Arm: Set four hardware breakpoints
    Arm --> Save
    Save: checked HMP savevm
    Save --> NoSnapshotError: Save failed
    Save --> Inject: Snapshot saved

    Inject: Type snippet plus private DONE emitter
    Inject: Press Enter once
    Inject --> Observe
    Inject --> PrimaryError: Injection or capture error

    Observe --> Completed: Exact DONE nonce
    Observe --> Fault: Selected IDT breakpoint
    Observe --> Timeout: Deadline with no observation
    Completed --> ProvisionalEvidence
    Fault --> ProvisionalEvidence
    Timeout --> ProvisionalEvidence
    PrimaryError --> ProvisionalEvidence

    ProvisionalEvidence: Write classification and current evidence
    ProvisionalEvidence --> SnapshotAvailable: Write succeeds
    ProvisionalEvidence --> EvidenceWriteError: Write fails; remember error
    EvidenceWriteError --> SnapshotAvailable: Continue transaction cleanup
    state SnapshotAvailable <<choice>>
    SnapshotAvailable --> Restore: Snapshot was saved
    SnapshotAvailable --> FinalReport: Save failed; no rollback possible
    Restore: checked HMP loadvm
    Restore --> RollbackError: Restore failed
    Restore --> Recovery: Snapshot restored

    Recovery: Guest must be running
    Recovery: Emit independent OK nonce through debugcon
    Recovery --> FinalReport: Exact nonce observed
    Recovery --> RecoveryError: Missing nonce or bad QMP state
    RecoveryError --> FinalReport: Record recovery error
    RollbackError --> FinalReport: Record rollback error
    FinalReport: Finalize JSON and Markdown with collected artifacts
    FinalReport --> FinalEvidenceError: Final write fails
    FinalReport --> FailureCheck: Final write succeeds

    state FailureCheck <<choice>>
    FailureCheck --> FailureEvidence: Primary, evidence, rollback, or recovery error
    FailureCheck --> [*]: Exit zero with classified outcome

    NoSnapshotError --> ProvisionalEvidence
    FinalEvidenceError --> [*]: Exit nonzero; reports may be partial or absent
    FailureEvidence: Preserve available evidence and recorded error phases
    FailureEvidence --> [*]: Exit nonzero
```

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
