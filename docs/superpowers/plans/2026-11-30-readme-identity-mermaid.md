# Crash Surgeon README Identity and Mermaid Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Present `crash-surgeon` as a public ring -1 fault laboratory with accurate HolyC context and four detailed, GitHub-renderable Mermaid diagrams.

**Architecture:** Keep all public orientation material in `README.md` so a GitHub visitor can understand the system without opening separate assets. Add a concise identity and HolyC section first, then embed four diagrams that separate architecture, Linux decision logic, Linux live-repair sequencing, and ZealOS transaction state.

**Tech Stack:** GitHub Flavored Markdown, Mermaid, Vale, temporary Mermaid CLI validation

**Spec:** `docs/superpowers/specs/2026-11-30-readme-identity-mermaid-design.md`

## Global Constraints

- Repository name remains `crash-surgeon`.
- Subtitle is exactly `A ring -1 fault lab for Linux, QEMU/KVM, ZealOS, and HolyC.`
- Mermaid source is embedded directly in `README.md` and requires no committed generated assets or JavaScript.
- The diagrams describe only implemented behavior.
- HolyC input limits are described as keyboard-automation bounds, never as a security sandbox.
- TempleOS and Terry A. Davis are described neutrally and respectfully.
- Existing milestone history, setup instructions, evaluation results, and safety caveats remain present.
- No runtime dependency, repository rename, package rename, or source-code change.

## Review Focus

- GitHub's Mermaid parser must accept all four blocks without syntax recovery or dropped labels.
- The Linux decision diagram must show that the model may veto a rules-approved patch but can never authorize one.
- The HolyC text and diagram must show unconditional checked rollback for `COMPLETED`, `FAULT`, and `TIMEOUT`.
- The README must not describe bounded HolyC input as sandboxed or safe against hostile guest code.
- The new orientation material must not remove or contradict the existing quick start, milestone status, hook points, or evaluation results.

---

## File Structure

- Modify: `README.md` for the public identity, HolyC primer, and four inline Mermaid diagrams.
- Preserve: `docs/visuals/overview.html` and `docs/visuals/decisions-and-surgery.html` as supplemental visuals.
- Preserve: `docs/temple.md` as the detailed ZealOS setup, implementation, and limitation reference.

### Task 1: Add the Public Identity and HolyC Orientation

**Files:**
- Modify: `README.md:1-20`

**Interfaces:**
- Consumes: the selected repository identity and safety language from the spec.
- Produces: the headings and terminology used by Task 2's Mermaid diagrams.

- [ ] **Step 1: Confirm the new identity and HolyC sections are absent**

Run:

```bash
rg -F 'A ring -1 fault lab for Linux, QEMU/KVM, ZealOS, and HolyC.' README.md
rg -F '## HolyC in this project' README.md
```

Expected: both commands exit 1 before the edit.

- [ ] **Step 2: Replace the opening with the selected identity**

Keep `# crash-surgeon`, add the exact subtitle immediately below it, and rewrite the opening paragraph to identify two implemented tracks:

1. Linux fault capture, evidence, deterministic triage, and opt-in guarded live repair.
2. ZealOS snapshot transactions for bounded HolyC snippets with completion, selected CPU-fault, and timeout classification.

- [ ] **Step 3: Add `## HolyC in this project` before `## Status`**

Explain these exact points in concise prose:

- HolyC is the C-like interactive systems language used by TempleOS and ZealOS.
- The guest uses a single ring-0 address space, so guest code has no user/kernel isolation boundary.
- The runner types one validated line through QMP, appends its private completion emitter before Enter, and classifies `COMPLETED`, `FAULT`, or `TIMEOUT` externally.
- Every classified outcome restores the pre-experiment snapshot and must prove recovery through a separate debugcon nonce.
- The 512-character and keyboard-character limits bound automation. The disposable VM is the containment boundary.
- Link the detailed implementation and source integrity material to `docs/temple.md`.

- [ ] **Step 4: Verify the required identity and safety text**

Run:

```bash
rg -F 'A ring -1 fault lab for Linux, QEMU/KVM, ZealOS, and HolyC.' README.md
rg -F '## HolyC in this project' README.md
rg -F 'not a security sandbox' README.md
rg -F 'docs/temple.md' README.md
```

Expected: all four commands exit 0.

- [ ] **Step 5: Run prose checks**

Run: `vale README.md`

Expected: `0 errors, 0 warnings and 0 suggestions`.

- [ ] **Step 6: Commit the orientation**

```bash
git add README.md
git commit -m "docs: introduce crash-surgeon and HolyC"
```

Include the repository-required `Co-Authored-By: Codex <codex@openai.com>` trailer.

### Task 2: Add Four Detailed Mermaid Diagrams

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: the track names, safety terms, and outcome names established by Task 1.
- Produces: four GitHub-renderable Mermaid blocks and the final public README.

- [ ] **Step 1: Confirm the four-diagram contract fails before the edit**

Run: `test "$(rg -c '^```mermaid$' README.md)" -eq 4`

Expected: exit 1 because the README has no Mermaid blocks.

- [ ] **Step 2: Add `## Architecture and trust boundaries` with a Mermaid flowchart**

Use `flowchart LR` with these subgraphs and edges:

- Host control: `agent/surgeon.py`, `agent/temple.py`, deterministic gates, drgn, report artifacts.
- QEMU/KVM boundary: GDB stub, QMP, debugcon, snapshot and dump services.
- Linux guest: crash module, kernel fault paths, registers and memory.
- ZealOS guest: HolyC shell, IDT handlers, disposable qcow2 state.
- Label GDB reads/writes, QMP lifecycle/snapshot operations, debugcon nonce output, ELF dump analysis, and report generation.
- Visually mark the guest side as disposable and outside the host trust boundary.

- [ ] **Step 3: Add `## Linux crash-surgery decision flow` with a Mermaid flowchart**

Use `flowchart TD` and include:

- Fault or handled exception entry.
- Frozen `pt_regs`, instruction, context, lock, bug-table, dump, and drgn evidence.
- Deterministic checks for kernel mode, interrupt or atomic context, held locks, core text, supported instruction, and bug-table membership.
- `PASS_TO_LINUX`, `HALT_FOR_DUMP`, and `PATCH_CANDIDATE` outcomes.
- Optional model veto only after deterministic approval.
- observe-only reporting and opt-in patch branches.

- [ ] **Step 4: Add `## Linux live-repair sequence` with a Mermaid sequence diagram**

Use participants `Guest`, `QEMU`, `GDB`, `Surgeon`, `QMP`, and `drgn`. Show:

- Trigger, hardware breakpoint, register and instruction capture.
- Pre-oops dump creation and drgn inspection.
- An `alt` block for observe-only, unsafe halt, and approved patch.
- Patch disassembly validation before model evaluation, read-back verification, saved vCPU register restoration, resume at the repaired instruction, `SURVIVED`, and health check.

- [ ] **Step 5: Add `## ZealOS and HolyC transaction lifecycle` with a Mermaid state diagram**

Use `stateDiagram-v2` and show:

- Validation before QEMU boot.
- IDT discovery and hardware breakpoint setup.
- Checked `savevm` before HolyC injection.
- One shell line containing the snippet and private completion emitter.
- `COMPLETED`, `FAULT`, and `TIMEOUT` branches.
- Provisional evidence before rollback.
- Checked `loadvm` on success and failure paths.
- Independent recovery nonce and final report.
- Nonzero terminal states for save, restore, recovery, or evidence failure.

- [ ] **Step 6: Confirm the README contains exactly four Mermaid blocks**

Run: `test "$(rg -c '^```mermaid$' README.md)" -eq 4`

Expected: exit 0.

- [ ] **Step 7: Render-check all Mermaid blocks**

Run:

```bash
npx -y @mermaid-js/mermaid-cli@11.12.0 -i README.md -o /tmp/crash-surgeon-readme-rendered.md
```

Expected: exit 0 and four generated diagram assets referenced by `/tmp/crash-surgeon-readme-rendered.md`. Do not add generated assets or package metadata to the repository.

- [ ] **Step 8: Verify prose and repository cleanliness**

Run:

```bash
vale README.md
git diff --check
git status --short
```

Expected: Vale reports zero findings, `git diff --check` prints nothing, and only `README.md` is modified.

- [ ] **Step 9: Inspect the final README against the review focus**

Confirm manually that all existing status, quick-start, hook-point, evaluation,
and safety sections remain. No diagram grants model authority to patch. Every
ZealOS classified outcome reaches checked rollback. The HolyC section names the
disposable VM as the containment boundary.

- [ ] **Step 10: Commit the diagrams**

```bash
git add README.md
git commit -m "docs: add crash-surgeon Mermaid architecture"
```

Include the repository-required `Co-Authored-By: Codex <codex@openai.com>` trailer.

## Final Verification

- [ ] Run `brigade work verify run --target . --command 'vale README.md' --capture auto` and record the audit-only receipt.
- [ ] Run `brigade work verify run --target . --command 'git diff --check' --capture auto` if Brigade accepts the Git command. Otherwise run `git diff --check` directly and record the policy rejection.
- [ ] Run the pinned Mermaid CLI command once more on the committed README.
- [ ] Confirm `git status --short` is clean and no `package.json`, lockfile, generated SVG, PNG, or rendered Markdown was added.
- [ ] Request one fresh whole-branch documentation review against this plan and its spec.
