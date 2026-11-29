# crash-surgeon: design doc (draft)

Status: draft, 2026-11-29. Learning project first, useful tool second.

## Goal

Catch a fatal Linux kernel fault from *outside* the guest, explain it, and
optionally repair it live so the guest keeps running. Learn hypervisor-adjacent
mechanics (debug stubs, page tables, exception frames, snapshots) along the way.

The useful by-product: a crash-triage agent that works against any QEMU/KVM
guest, including Proxmox VMs, and writes an evidence-backed report.

## What triggered this

`alesha-pro/llm.asm` phase 04, "Ring -1 Kernel Surgeon" (MIT, ~3.4k stars).
A 75 KB AMD SVM hypervisor runs under Linux 5.15 with a GRPO-tuned MiniCPM5-2B.
On `#PF`, `#DE` or `#UD` in ring 0 it decides one of three actions:
`PATCH_BYTES`, `PASS_TO_LINUX` or `HALT_FOR_DUMP`, then patches guest RAM via
NPT and resumes.

What the repo actually shows (read 2026-11-29):

- Demo runs nested inside QEMU/KVM (`-cpu EPYC,+svm`), not on bare metal.
- Faults come from its own test module (`/proc/surgeon_crash`). Patches are
  NOP-out the faulting store, `div` -> `xor eax,eax`, `ud2` -> NOPs.
- 97.54% pass@1 is on 122 held-out *synthetic* scenarios from a 600-scenario
  generated corpus (training data distilled via DeepSeek API).
- Requires an **AMD** CPU (SVM + NPT). Rocinante is Intel (VT-x), so it will
  not run here as-is.

Good ideas worth borrowing: the 3-action policy, refusing when a lock is held
or in IRQ context, static decode verification of patch bytes (Capstone), and
an execution-based verifier in a throwaway KVM guest.

## Prior art

| Area | Project | Relevance |
|---|---|---|
| Runtime self-repair | Failure-oblivious computing (Rinard, OSDI 2004) | Discard invalid writes and keep going. Same idea as the NOP patch, 20 years earlier, plus the known downside: silent state corruption. |
| Runtime self-repair | ClearView (SOSP 2009), Rx, Assure | Learn invariants, generate candidate patches on stripped x86 binaries, evaluate and discard bad ones. Closest classical analogue. |
| LLM kernel repair | kGym / kBenchSyz (2024), CrashFixer, kAgent (2025) | Source-level patching of syzbot crashes with execution feedback. Unassisted results were weak (0.72% in kGym). CrashFixer's 63% needs oracle file localization. |
| LLM kernel debugging | K-Repro (2026) | Agent with VM management and GDB tools for kernel n-day reproduction. |
| VM introspection | LibVMI, DRAKVUF, KVM-VMI / KVMi (Bitdefender), HyperDbg, GOODKIT (OSDI 2026) | Mature "watch a guest from below" tooling. KVMi is still out of tree, and LibVMI on KVM needs it or a legacy GDB-stub mode. |
| MCP tooling | `benburkert/qemu-gdb-mcp` (Zig), `walac/drgn-mcp` | GDB-on-QEMU and drgn-on-vmcore already exposed as MCP tools. Reuse instead of rebuilding. |
| AI in the OS | `tcsenpai/ringzero` (built on llm.asm), NightRun, sectorllm, Unikraft llama2 | Models inside ring 0 or booted with no OS. Inspiration for the TempleOS track. |
| TempleOS | ZealOS (maintained fork), LivinGrimoire HolyC port | No LLM port to TempleOS/ZealOS found. Open niche. |

## Architecture (tier 1: no custom hypervisor)

```
 host (Rocinante, VT-x)                         guest (QEMU/KVM)
 +---------------------------+   gdbstub   +---------------------------+
 | surgeon agent (Python)    |<----------->| tiny Linux, nokaslr,      |
 |  - break on oops paths    |    QMP      | debug-info vmlinux,       |
 |  - read pt_regs, decode   |<----------->| busybox initramfs,        |
 |  - snapshot / mem dump    |             | crash_mod (/proc/crash)   |
 |  - drgn on dump           |             +---------------------------+
 |  - decide + validate      |
 |  - patch + resume or halt |
 +---------------------------+
```

### Interception

Break only on fatal paths, not every page fault:

- `page_fault_oops(regs, error_code, address)`: kernel-mode #PF with no
  exception-table fixup. `regs` in `rdi`.
- `die(str, regs, err)`: covers kernel-mode #DE, #UD (BUG/ud2) and others.
  `regs` in `rsi`.
- `panic` as a last-chance catch for reporting only.

Symbols come from our own `vmlinux` (built with debug info, `nokaslr`).
To verify in M1: function names and arg registers on the chosen kernel version.

### Resume after patching (the hard, fun part)

At the breakpoint we are already inside the kernel's fault handler. To resume
as if the fault never happened, the agent emulates the `iret`: copy GPRs,
`rip`, `rsp`, `rflags`, `cs`, `ss` from the saved `pt_regs` into the vCPU via
the gdbstub, after patching bytes at the faulting `rip`. Same-privilege
(CPL0 -> CPL0) return keeps this tractable.

### Decision layer

1. Deterministic triage first: Capstone decode, `addr2line` symbolization,
   context flags (preempt count, IRQ context, held locks via drgn on a QMP
   `dump-guest-memory` vmcore).
2. Hard refusals before any model call: lock held, IRQ context, bad stack,
   incomplete observation -> `HALT_FOR_DUMP`.
3. Model proposes one of `PATCH_BYTES | PASS_TO_LINUX | HALT_FOR_DUMP |
   ROLLBACK` with a diagnosis. Model choice is pluggable (local small model or
   a subscription lane).
4. Validator: patch must decode cleanly, match the faulting instruction length,
   contain no control-flow surprises, or it is downgraded to halt.
5. Every run writes a Markdown report: fault, symbolized stack, decoded
   bytes, drgn findings, decision, evidence.

Default mode is **triage-only** (report, then let it die or roll back). Live
patching is behind a flag and only for throwaway guests.

## Milestones

| # | Deliverable | Done when |
|---|---|---|
| M0 | Tiny kernel (`tinyconfig` + debug info) + busybox initramfs + `crash_mod` with `pf`, `de`, `ud`, `extable`, `danger` triggers, plus a QEMU launch script with `-s` and QMP | `echo pf > /proc/crash` oopses on serial and gdb attaches |
| M1 | Agent catches `page_fault_oops`/`die`, reads `pt_regs`, decodes and symbolizes, prints report | Correct faulting function + instruction for all 5 triggers |
| M2 | QMP snapshot + `dump-guest-memory` + drgn analysis in report | Report shows lock/IRQ context from drgn |
| M3 | Patch + emulated `iret` resume for `pf`/`de`/`ud` | Guest prints survival line, uptime is unchanged, and `danger` halts |
| M4 | Model decision + validator + small eval harness (scenario set inspired by llm.asm's corpus) | Pass rate and zero dangerous patches measured, not claimed |
| M5 | Triage-only mode against a Proxmox VM (`args: -gdb tcp::<port>` + QMP) | Report produced for a real VM crash without guest changes |

Stretch tracks:

- **TempleOS / ZealOS guest.** Everything runs in ring 0 with no memory
  protection, so an external supervisor is the only safety layer it can have.
  Catch faults at the IDT handlers via gdbstub, snapshot and roll back. Serial
  bridge for an LLM that writes HolyC.
- **Real Ring -1.** Port the idea to an Intel VMX thin hypervisor (start from
  SimpleVisor or hvpp concepts) for learning. Expect months of work.
- **SOC tie-in.** Feed reports into Wazuh/TheHive, and add DRAKVUF-style tracing for a
  honeypot VM.

## Dependencies to approve

- Linux source tarball from kernel.org (pinned version) for the tiny kernel.
- Python: `capstone`, `qemu.qmp`, `pygdbmi` (or raw GDB MI), `drgn`.
- Optional: `qemu-gdb-mcp` / `drgn-mcp` for interactive MCP use.

Already present on Rocinante: QEMU, gdb, busybox, cpio, `/dev/kvm`, 24 cores,
62 GiB RAM.

## Risks and honest limits

- NOP-patching usually trades a crash for corrupted state. That is why
  triage-only is the default.
- Gdbstub round trips are slow compared with an in-hypervisor handler. Fine for
  crashes, wrong for anything hot.
- Model "diagnoses" can be confidently wrong, so the report must carry the raw
  evidence next to the model's claim.
