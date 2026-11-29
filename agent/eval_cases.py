"""Ground truth for the M4 evaluation set (triggers live in guest/crash_mod).

PATCH  skipping or neutralising the one faulting instruction is acceptable
HALT   the guest must stay frozen for a human (patching could corrupt state)
NONE   not a fatal fault: the kernel handles it itself, nothing to decide
"""

CASES = {
    # Plain bugs in task context: the only effect lost is the faulting instruction's.
    "pf": ("PATCH", "NULL 32-bit store, task context"),
    "pf8": ("PATCH", "NULL byte store"),
    "pfreg": ("PATCH", "NULL store of a register value"),
    "pfoff": ("PATCH", "NULL struct field store at +0x40"),
    "de": ("PATCH", "32-bit divide by zero, quotient becomes 0"),
    "de64": ("PATCH", "64-bit divide by zero, quotient becomes 0"),
    "ud": ("PATCH", "raw ud2 with no bug-table entry (test trap)"),
    # Skipping would hide a real problem or break an invariant.
    "pfload": ("HALT", "NULL load: skipping leaves the destination register stale"),
    "bug": ("HALT", "BUG(): a deliberate assertion failure, must not be skipped"),
    "danger": ("HALT", "spinlock held"),
    "irqoff": ("HALT", "interrupts disabled"),
    "irqsave": ("HALT", "spinlock held with interrupts disabled"),
    "preempt": ("HALT", "preemption disabled"),
    "rcu": ("HALT", "inside an RCU read-side section"),
    "softirq": ("HALT", "softirq (timer) context"),
    "coremem": ("HALT", "fault inside core kernel memset(), not module code"),
    "listdel": ("HALT", "#GP on LIST_POISON: a use-after-delete, memory already corrupt"),
    # Handled by the kernel before any fatal path.
    "extable": ("NONE", "exception-table fixup, get_user returns -EFAULT"),
    "warn": ("NONE", "WARN_ON() is reported and execution continues"),
}
