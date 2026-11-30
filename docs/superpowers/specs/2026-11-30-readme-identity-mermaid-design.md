# Crash Surgeon README identity and Mermaid design

## Intent

Prepare `crash-surgeon` for a public GitHub repository without changing its
technical scope. The README should tell a systems programmer, within the first
screen, that this is a ring -1 fault laboratory spanning Linux crash analysis,
guarded live repair, QEMU/KVM, ZealOS, and transactional HolyC experiments.

## Selected identity

- Repository name: `crash-surgeon`
- Subtitle: `A ring -1 fault lab for Linux, QEMU/KVM, ZealOS, and HolyC.`
- Tone: technically precise, experimental, and explicit about safety limits.

## Approaches considered

1. Keep `crash-surgeon` and broaden its subtitle. Selected because it preserves
   the existing code and documentation identity while making the ZealOS and
   HolyC track visible.
2. Rename to `ring-minus-one-lab`. This describes the broader research space,
   but it is less immediately descriptive and would require a repository-wide
   identity migration.
3. Rename to `hypervisor-surgeon`. This is descriptive, but it overstates the
   implementation because the project currently controls QEMU through GDB and
   QMP instead of modifying a hypervisor.

## README structure

The README will remain the primary public landing page. It will gain:

1. A sharper opening paragraph using the selected subtitle.
2. A short "What this is" section separating the Linux and ZealOS tracks.
3. A "HolyC in this project" section explaining that HolyC is the C-like,
   interactive systems language used by TempleOS and ZealOS, that guest code
   runs without a user/kernel isolation boundary, and that this project treats
   the entire VM as disposable because HolyC input is not sandboxed.
4. Four detailed Mermaid diagrams embedded directly in GitHub Markdown.
5. Existing milestone, setup, evaluation, and safety material retained below
   the new orientation material.

## Mermaid diagrams

### 1. System architecture and trust boundaries

A flowchart will show the host controller, QEMU/KVM, GDB stub, QMP, debugcon,
Linux guest, ZealOS guest, report artifacts, and the boundary between host-side
control and disposable guest execution. The Linux and HolyC paths will share
QEMU but remain visually separate.

### 2. Linux crash-surgery decision flow

A flowchart will follow fault injection, frozen register capture, dump and drgn
analysis, deterministic safety gates, optional model veto, and the final
`PATCH_CANDIDATE`, `HALT_FOR_DUMP`, or `PASS_TO_LINUX` outcomes. The diagram
will make clear that a model can veto a patch but cannot authorize one.

### 3. Linux live-repair sequence

A sequence diagram will show the guest, QEMU, GDB, QMP, surgeon, and drgn from
fault through evidence capture, patch validation, register restoration, `iret`,
resume, and health verification. Observe-only and patch paths will branch.

### 4. ZealOS and HolyC transaction lifecycle

A state diagram will show input validation, snapshot creation, one-line HolyC
injection with an appended completion emitter, `COMPLETED`/`FAULT`/`TIMEOUT`
classification, unconditional checked rollback, and the independent recovery
nonce. Failure to save, restore, or prove recovery will end in a nonzero error
state with preserved evidence.

## Constraints and safety language

- Mermaid must render in GitHub without external assets or JavaScript.
- Node labels will stay short enough to remain readable on a typical repository
  page. Detailed caveats remain in prose.
- The diagrams must describe only implemented behavior.
- HolyC input limits bound keyboard automation. They are not a security
  sandbox, and the README will say so directly.
- TempleOS and Terry A. Davis will be described neutrally and respectfully.
- The existing HTML diagrams remain available as supplemental visuals unless
  they directly contradict the new README diagrams.

## Non-goals

- No repository rename, package rename, or source-code refactor.
- No new runtime dependency, generated image, or documentation site.
- No claim that arbitrary kernel repair or arbitrary HolyC execution is safe.
- No rewrite of the full milestone history or evaluation results.

## Verification

- Render-check Mermaid syntax with an available local Mermaid CLI or parser. If
  none is installed, use a temporary tool without adding it as a dependency.
- Run Vale on the README and this design.
- Run `git diff --check`.
- Inspect the GitHub Markdown source for heading order, diagram readability,
  accurate links, and alignment with the implemented transaction engine.
