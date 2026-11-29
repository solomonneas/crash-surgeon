# crash-surgeon

Catch a fatal Linux kernel fault from outside the guest, explain it, and
(later, behind a flag) repair it live. A learning project inspired by the
"Ring -1 Kernel Surgeon" in [alesha-pro/llm.asm](https://github.com/alesha-pro/llm.asm),
rebuilt on QEMU/KVM + GDB stub so it runs on Intel hosts. Design and prior
art: [docs/design.md](docs/design.md).

## Status

- **M0 done:** debug kernel (Linux 6.18.65 LTS, `tinyconfig` + DWARF5,
  `nokaslr`), busybox initramfs, `crash_mod` fault triggers, QEMU launcher
  with GDB stub and QMP, smoke tests.
- **Next, M1:** Python agent that stops on the fatal path, reads `pt_regs`,
  decodes with Capstone, symbolizes, and writes a report.

## Quick start

Needs: `qemu-system-x86_64`, `/dev/kvm`, `gdb`, static `busybox`, `cpio`,
kernel build deps (`flex`, `bison`, `libelf-dev`, `bc`).

```sh
make all          # fetch + checksum kernel, build bzImage/vmlinux, module, initramfs
make smoke        # boot once per trigger, assert the expected oops
make gdb-smoke    # stop in page_fault_oops / die and print the faulting instruction
make run          # interactive shell; try: sh -c 'echo pf > /proc/crash'
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt   # agent deps
```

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
