# ZealOS Transaction Runner Design

## Intent

Turn the fixed ZealOS fault demonstration into a disposable HolyC experiment
runner. A user can submit one bounded snippet, observe whether it completes,
faults, or stops making progress, receive an evidence-backed report, and return
the guest to the exact pre-experiment snapshot.

The feature serves local learning and debugging. It provides a safe external
recovery boundary around code running in ZealOS's single ring-0 address space.

## Goals

- Accept one HolyC snippet from a command-line argument or UTF-8 text file.
- Reject unsupported or oversized input before booting the guest.
- Arm the existing exception-handler breakpoints and save a snapshot before
  executing the snippet.
- Classify the run as `COMPLETED`, `FAULT`, or `TIMEOUT`.
- Write Markdown and JSON evidence for every classification.
- Restore the snapshot after every run, including successful runs.
- Prove recovery with the existing unique debugcon nonce and QMP running-state
  check.
- Preserve the existing `install`, fixed-trigger `run`, and `temple-check`
  behavior.

## Non-goals

- Connecting an LLM or automatically generating HolyC.
- Keeping guest changes from a successful experiment.
- Supporting interactive or multi-command sessions.
- Treating ZealOS as a security boundary for hostile code.
- Generalizing the transaction runner to Linux or Proxmox in this milestone.
- Adding dependencies.

## Constraints

- Continue using the existing local QEMU, QMP, GDB MI, Capstone, debugcon, and
  qcow2 implementation.
- Bind the GDB stub to loopback and keep QMP on a private Unix socket.
- Input is one line, at most 512 UTF-8 characters, and must be representable by
  the QMP keyboard encoder. Newlines and unsupported key sequences fail before
  QEMU starts.
- Default experiment timeout is 30 seconds and is configurable from 1 through
  300 seconds.
- Reports and temporary artifacts remain under the existing ignored `build/`
  tree.

## Approaches

### Selected approach: extend `agent/temple.py`

Add an `experiment` mode beside `install` and `run`. Reuse the existing boot,
IDT discovery, breakpoint, snapshot, screenshot, report, and recovery paths.
Both modes run through one internal transaction engine. The fixed-trigger
wrapper requires a `FAULT` result with its expected vector, while the experiment
wrapper accepts every classified outcome. The experiment runner submits a
generated debugcon completion function as a second, newline-delimited shell
command after the user snippet. Seeing that marker means the snippet returned
normally.

This approach keeps the first version small and makes the fixed-trigger
acceptance suite exercise the same machinery used by experiments.

### Considered: a separate experiment program

A new program would isolate the interface, but it would duplicate the fragile
ZealOS boot and rollback lifecycle or require a refactor before delivering user
value. That additional boundary is not justified for the first version.

### Considered: retain state after successful snippets

Keeping successful changes would make the runner more interactive, but it
would weaken the transaction guarantee and make later experiments depend on
earlier ones. This milestone always restores.

## Interface

The new entry point is:

```sh
.venv/bin/python agent/temple.py experiment --code 'I64 answer=40+2;'
.venv/bin/python agent/temple.py experiment --code-file example.HC
```

`--code` and `--code-file` are mutually exclusive and exactly one is required
in `experiment` mode. `--timeout` defaults to 30 seconds. `--out` keeps its
current meaning.

The process exits zero when the transaction completes and recovery is proven,
regardless of whether the snippet completed, faulted, or timed out. It exits
nonzero when setup, reporting, rollback, or recovery proof fails. The JSON
classification is the machine-readable experiment result.

## Execution Flow

1. Validate and normalize input before launching QEMU.
2. Boot the installed ZealOS disk and wait for the shell.
3. Attach GDB, discover the four IDT handlers, and arm hardware breakpoints.
4. Save the pre-experiment snapshot.
5. Submit the snippet, then submit a generated debugcon completion function as
   a second shell command.
6. Start the experiment timeout after keyboard injection finishes. Wait
   concurrently for the completion marker, an exception breakpoint, QEMU exit,
   or the timeout.
7. Capture evidence for the observed outcome.
8. Stop the guest when needed, restore the snapshot, detach GDB cleanly, and
   resume the restored machine.
9. Submit the existing recovery nonce function and require the exact nonce in
   debugcon plus QMP status `running`.
10. Write JSON and Markdown reports, then terminate the local QEMU process.

## Outcome Evidence

Every result records the source kind, a SHA-256 digest of the normalized code,
the timeout, keyboard-injection and execution timings, snapshot name, outcome,
rollback status, recovery nonce, debugcon path, and pre- and post-rollback
screenshots. Completion and recovery markers use distinct `DONE` and `OK`
prefixes because they share one debugcon log.

`FAULT` also records the current vector, exception frame, registers,
faulting bytes, and disassembly through the existing fault reporter.

`TIMEOUT` records the timeout screenshot and QMP state. It does not claim the
guest is hung, only that the completion marker and selected CPU exceptions were
not observed before the deadline.

The report includes the submitted code because this is a local experiment
artifact. The source file itself is not copied into the repository.

## Testing

- Unit tests cover argument validation, input limits, supported characters,
  completion-marker detection, outcome classification, and report rendering.
- Existing `make temple-check` remains the regression test for #DE, #UD, and
  #GP rollback.
- A new acceptance target runs a harmless snippet, requires `COMPLETED`, then
  verifies rollback and the recovery nonce. A deliberate fault remains covered
  by `make temple-check`.
- The full `make check` suite must remain unchanged and pass.

## Failure Policy

Failure to classify an experiment still triggers rollback. Failure to restore
or prove recovery is a hard process failure and keeps all available evidence.
The tool never reports success based on OCR. Debugcon provides the automated
completion and recovery proofs, while screenshots remain human evidence.

