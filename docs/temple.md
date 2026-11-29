# ZealOS fault capture and rollback

This learning track adds an external recovery boundary for ZealOS, a modernized
fork of TempleOS. TempleOS is the public-domain work of Terry A. Davis. Its
design uses a single 64-bit address space and runs system and user code at ring
0, so ordinary memory protection does not separate faults from the rest of the
system. This tool catches selected CPU exceptions before ZealOS's handler runs,
records the machine state, then restores a QEMU snapshot.

## Setup

Requirements: QEMU x86-64 with KVM, `qemu-img`, `gdb`, `tesseract`, and the
repository's `.venv` dependencies. On this workstation, the ISO is stored in
`build/temple/isos/`, which is ignored by Git.

```sh
make temple-fetch
make temple-install
make temple-check
```

`temple-install` creates `build/temple/disk.qcow2`, boots the ISO with that
disk, and uses QMP key events with screen OCR checks to dismiss the splash and
answer the documented installer prompts. The ISO installer asks to install to
the disk (`Y`), create a new install (`I`), then reboot (`Y`). The automation
follows the public [ZealOS QEMU install guide](https://zeal-operating-system.github.io/ZealOS-wiki/Installing-(QEMU)).

If screen OCR or keyboard injection is unreliable on a different QEMU display
backend, run the same QEMU arguments interactively and follow those three
prompts, then rerun `make temple-check`.

## ISO source and integrity

The selected image is ZealOS's BIOS build, which fits this project's legacy
BIOS QEMU setup. The ZealOS project describes it as a modernized TempleOS fork.
The release also publishes a BSD-2 licensed UEFI image; this task uses the
separately published Public Domain BIOS image.

- Release: [ZealOS pre-built ISOs](https://github.com/Zeal-Operating-System/ZealOS/releases/tag/latest)
- Asset: `ZealOS-PublicDomain-BIOS-2026-11-24-03_31_53.iso`
- Published SHA-256: `68b84926eb732320ccd30b968baefbc1c8b95bfb1246231d8f67177b5960c673`
- Observed SHA-256 on 2026-11-29: `68b84926eb732320ccd30b968baefbc1c8b95bfb1246231d8f67177b5960c673`

The fetch script checks the published digest before each use. The asset URL is
the ZealOS GitHub release asset. The release metadata was retrieved on
2026-11-29; the publication date shown by GitHub is 2026-11-24.

## IDT capture path

The runner launches QEMU with a random loopback GDB port, a private QMP Unix
socket, a VGA framebuffer, and the installed qcow2 disk. It waits for the guest
display, attaches the existing `surgeon.Gdb` MI wrapper, and asks QEMU's HMP
`info registers` command for IDTR base and limit. In 64-bit mode each IDT entry
is 16 bytes. The runner reads entries 0 (#DE), 6 (#UD), 13 (#GP), and 14 (#PF)
through GDB, reconstructs each handler address, and sets four hardware
execution breakpoints. Four slots match the x86 debug-register limit.

The runner saves a QEMU `savevm` snapshot after the handler breakpoints are
armed. It types the trigger into the guest, then captures the hardware stop
before the guest exception handler executes. The report includes the vector,
error code (zero for exceptions without a CPU error-code frame), handler RIP,
fault RIP recovered from the exception stack, general registers, instruction
bytes decoded with Capstone, a JSON sidecar, and a fault screendump. It then
issues `loadvm` and sends a HolyC function that writes `OK` plus a random
per-run nonce and newline to QEMU's debugcon device at I/O port `0xE9` using
`OutU8`. It waits up to 15 seconds for the exact bytes in the run's
`.debugcon.log`. The alive screenshot remains human-readable evidence. OCR does
not prove recovery output.

The acceptance runner exercises three short guest-side ZealC/HolyC expressions:

- `de`: divide by a zero held in a variable, expected #DE.
- `ud`: emit invalid opcode bytes `0x0F, 0x0B` with the assembler's `DU8` data
  directive, expected #UD.
- `gp`: write through a non-canonical address, expected #GP.

`make temple-check` requires all three vectors to be caught, the snapshot to be
restored, and the unique alive token to be found in debugcon.

Reports and paired PNGs go under `build/reports/temple/`.

## Limits

This is an emulator experiment, not a production crash dumper. It depends on
QEMU's GDB stub, HMP output format, VGA keyboard input, a compatible BIOS ISO,
and the current ZealOS exception-frame layout. A handler may use an IST stack or
change its entry code in a future release. In those cases the IDT or stack-frame
decoder needs to be updated. The rollback loses all guest changes made since
the snapshot. It demonstrates that the OS resumes after selected CPU
exceptions; it does not show that the exception itself was repaired.
