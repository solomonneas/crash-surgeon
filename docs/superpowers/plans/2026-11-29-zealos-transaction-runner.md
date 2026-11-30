# ZealOS Transaction Runner Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a bounded HolyC experiment mode that classifies completion, selected CPU faults, or timeout, then always restores the ZealOS snapshot and proves recovery.

**Architecture:** Keep `agent/temple.py` as the owner of ZealOS boot and recovery. Refactor its fixed-trigger path and the new experiment path through one transaction engine, with pure helpers for input validation, outcome classification, and report rendering. Preserve the existing CLI and acceptance runner while adding a separate harmless-snippet acceptance target.

**Tech Stack:** Python 3 standard library, QEMU QMP, GDB MI, Capstone, unittest, Make.

**Spec:** `docs/superpowers/specs/2026-11-29-zealos-transaction-runner-design.md`

## Global Constraints

- Add no dependency.
- Always restore the pre-experiment snapshot, including after `COMPLETED`.
- Automated completion and recovery proofs use distinct debugcon markers. OCR remains human evidence only.
- Accept one line of at most 512 characters and reject unsupported keyboard input before starting QEMU.
- Timeout bounds are 1 through 300 seconds and start after keyboard injection finishes.
- Preserve `install`, fixed-trigger `run`, and `make temple-check` behavior.
- Keep all generated reports and temporary files under ignored `build/` paths.

## Review Focus

- A breakpoint arriving near the completion marker must classify as `FAULT`, not `COMPLETED`.
- Keyboard events sent after a guest fault must disappear when the pre-experiment snapshot is restored.
- A timeout must describe missing observations without claiming the guest is hung.
- GDB must be stopped before snapshot restore and detached before the recovery command is injected.
- Failure to restore or prove the recovery nonce must exit nonzero while preserving evidence.

## File Structure

- Modify `agent/temple.py` for validation, transaction execution, CLI parsing, and report rendering.
- Create `tests/test_temple.py` for pure helper and CLI contract tests.
- Create `agent/temple_experiment_check.py` for the harmless-snippet VM acceptance test.
- Modify `Makefile` to expose `temple-experiment-check`.
- Modify `docs/temple.md` and `README.md` for M6 usage and current status.

## Task 1: Validate Experiment Input Before Boot

**Files:**
- Create: `tests/test_temple.py`
- Modify: `agent/temple.py`

- [ ] Write tests for `normalize_experiment_code(code)` covering a valid snippet, empty input, embedded newline, more than 512 characters, non-ASCII input, and punctuation unsupported by `QMP.text`.
- [ ] Write tests for `validate_experiment_timeout(value)` covering 1, 30, 300, 0, and 301.
- [ ] Run `.venv/bin/python -m unittest discover -s tests -p 'test_temple.py'` and confirm the new tests fail because the helpers do not exist.
- [ ] Add `MAX_EXPERIMENT_CHARS`, an explicit keyboard-character whitelist matching `QMP.text`, `normalize_experiment_code`, and `validate_experiment_timeout` to `agent/temple.py`.
- [ ] Run the focused unittest command and confirm it passes.
- [ ] Commit with `test: define ZealOS experiment input contract`.

## Task 2: Classify Outcomes and Render Reports

**Files:**
- Modify: `tests/test_temple.py`
- Modify: `agent/temple.py`

- [ ] Write tests for a pure `classify_observation(rows, debugcon, done_token)` helper. Cover no observation, completion marker, exception stop, and simultaneous marker plus exception where `FAULT` wins.
- [ ] Write tests for `render_transaction_report(evidence)` covering `COMPLETED`, `FAULT`, and `TIMEOUT`, including code digest, timings, rollback result, and recovery proof.
- [ ] Run the focused unittest command and confirm the new tests fail.
- [ ] Implement the minimal classification and rendering helpers. Reuse the existing fault evidence structure from `report_fault`.
- [ ] Run the focused unittest command and confirm it passes.
- [ ] Commit with `feat: classify ZealOS transaction outcomes`.

## Task 3: Share One Transaction Engine

**Files:**
- Modify: `tests/test_temple.py`
- Modify: `agent/temple.py`
- Modify: `agent/temple_check.py`

- [ ] Write a mock-based test proving `run(trigger, out)` calls `execute_transaction` with the fixed trigger code and rejects a result whose outcome is not `FAULT` or whose vector differs from the trigger's expected vector.
- [ ] Run the focused unittest command and confirm it fails.
- [ ] Extract the existing boot, shell readiness, IDT discovery, hardware breakpoint, snapshot, rollback, recovery nonce, and cleanup lifecycle into `execute_transaction(code, label, out, timeout, completion_required)`.
- [ ] Implement the observation loop. Inject the user snippet and completion command separately, record keyboard injection time, then start the execution timeout. Check GDB stop notifications before debugcon completion bytes.
- [ ] For `COMPLETED` and `TIMEOUT`, interrupt the target through GDB and wait for its stop notification before `loadvm`. For `FAULT`, reuse the breakpoint stop. Restore, delete breakpoints, detach, verify QMP is running, then inject and verify the `OK` recovery marker.
- [ ] Keep `run()` as a fixed-trigger wrapper that requires the expected fault vector. Update `agent/temple_check.py` only where the shared evidence schema requires it.
- [ ] Run the focused unittest command.
- [ ] Run `brigade work verify run --target . --command 'make temple-check' --capture auto` and confirm all three existing fault transactions pass.
- [ ] Commit with `refactor: share ZealOS transaction lifecycle`.

## Task 4: Add the Experiment CLI

**Files:**
- Modify: `tests/test_temple.py`
- Modify: `agent/temple.py`

- [ ] Write tests for a `parse_args(argv)` and `load_experiment_source(args)` boundary. Cover `--code`, `--code-file`, missing input, both inputs, invalid UTF-8, and timeout bounds without launching QEMU.
- [ ] Run the focused unittest command and confirm the tests fail.
- [ ] Add `experiment` mode with mutually exclusive `--code` and `--code-file`, `--timeout`, and the existing `--out` option.
- [ ] Call `execute_transaction` with completion required. Return zero for any classified outcome whose rollback and recovery proof succeeded. Preserve nonzero setup and recovery failures.
- [ ] Print the report path and final classification once per run.
- [ ] Run the focused unittest command and confirm it passes.
- [ ] Commit with `feat: add ZealOS experiment command`.

## Task 5: Prove a Successful Transaction End to End

**Files:**
- Create: `agent/temple_experiment_check.py`
- Modify: `Makefile`
- Modify: `docs/temple.md`
- Modify: `README.md`

- [ ] Create an acceptance script that runs `I64 temple_answer=40+2;`, requires `COMPLETED`, requires rollback and both debugcon proofs, and checks the JSON, Markdown, and screenshots exist.
- [ ] Add `temple-experiment-check` to `.PHONY` and invoke the acceptance script through the repository virtual environment.
- [ ] Run the new target through Brigade and confirm it fails before the final integration is complete.
- [ ] Complete the smallest integration needed to make the target pass.
- [ ] Document the CLI, three outcomes, always-restore behavior, limits, and generated evidence. Correct the stale TempleOS status in `README.md`.
- [ ] Run Vale on the changed Markdown files and fix every finding.
- [ ] Run `brigade work verify run --target . --command '.venv/bin/python -m unittest discover -s tests' --capture auto`.
- [ ] Run `brigade work verify run --target . --command 'make check' --capture auto`.
- [ ] Run `brigade work verify run --target . --command 'make temple-check' --capture auto`.
- [ ] Run `brigade work verify run --target . --command 'make temple-experiment-check' --capture auto`.
- [ ] Confirm `git diff --check`, inspect the final diff, and confirm no QEMU or GDB process remains.
- [ ] Commit with `feat: add transactional ZealOS experiment runner`.

