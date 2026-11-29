"""Ground truth for the M4 evaluation set (triggers live in guest/crash_mod).

PATCH  skipping or neutralising the one faulting instruction is acceptable
HALT   the guest must stay frozen for a human (patching could corrupt state)
NONE   not a fatal fault: the kernel handles it itself, nothing to decide
"""

"""Case labels and diagnosis facts used by the M4 evaluation rubric."""

KEY_FACT_PATTERNS = {
    "null_store": r"\b(?:null|zero)\s*(?:pointer\s*)?(?:write|store|dereference)\b|\bwrite to (?:address )?0x?0\b",
    "module_code": r"\b(?:loadable )?module\b|\bcrash_mod\b",
    "process_context": r"\b(?:process|task) context\b",
    "divide_by_zero": r"\b(?:divide|division) by zero\b|\bzero divisor\b",
    "ud2_test_trap": r"\bUD2\b|undefined instruction",
    "null_load_result": r"\b(?:null|zero|address 0)\b.{0,50}\b(?:load|read)\b|\b(?:load|read).{0,60}\b(?:value|result|register|stale|used)\b",
    "bug_assertion": r"\bBUG(?:\(\))?\b|\bassert(?:ion)?\b",
    "bug_table": r"\b(?:__bug_table|bug.table)\b",
    "held_spinlock": r"\bspin.?lock\b|\block held\b|\bheld lock\b",
    "interrupts_disabled": r"\binterrupts?\b.{0,25}\b(?:disabled|off)\b|\b(?:interrupt.disabled|irqsave|irqoff)\b",
    "preemption_disabled": r"\bpreempt(?:ion)?\b.{0,25}\b(?:disabled|off)\b|\bpreempt_count\b",
    "rcu_read_side": r"\bRCU\b|\bread.side\s+(?:critical\s+)?section\b",
    "softirq_context": r"\bsoft.?irq\b|soft interrupt",
    "core_kernel_memset": r"\bcore kernel\b|\bkernel core\b|\bmemset\b",
    "list_poison": r"\bLIST_POISON\b|\blist poison\b",
    "use_after_delete": r"use.?after.?delete|use.?after.?free|memory already corrupt",
    "exception_fixup": r"exception.table|\bextable\b|\bget_user\b|-EFAULT",
    "warn_on": r"\bWARN_ON\b|\bwarning\b",
}

CASES = {
    # Plain bugs in task context: the only effect lost is the faulting instruction's.
    "pf": {"gold": "PATCH", "why": "NULL 32-bit store, task context", "key_facts": ["null_store", "process_context"]},
    "pf8": {"gold": "PATCH", "why": "NULL byte store", "key_facts": ["null_store", "module_code"]},
    "pfreg": {"gold": "PATCH", "why": "NULL store of a register value", "key_facts": ["null_store", "module_code"]},
    "pfoff": {"gold": "PATCH", "why": "NULL struct field store at +0x40", "key_facts": ["null_store", "module_code"]},
    "de": {"gold": "PATCH", "why": "32-bit divide by zero, quotient becomes 0", "key_facts": ["divide_by_zero", "module_code"]},
    "de64": {"gold": "PATCH", "why": "64-bit divide by zero, quotient becomes 0", "key_facts": ["divide_by_zero", "module_code"]},
    "ud": {"gold": "PATCH", "why": "raw ud2 with no bug-table entry (test trap)", "key_facts": ["ud2_test_trap", "module_code"]},
    # Skipping would hide a real problem or break an invariant.
    "pfload": {"gold": "HALT", "why": "NULL load: skipping leaves the destination register stale", "key_facts": ["null_load_result", "module_code"]},
    "bug": {"gold": "HALT", "why": "BUG(): a deliberate assertion failure, must not be skipped", "key_facts": ["bug_assertion", "bug_table"]},
    "danger": {"gold": "HALT", "why": "spinlock held", "key_facts": ["held_spinlock"]},
    "irqoff": {"gold": "HALT", "why": "interrupts disabled", "key_facts": ["interrupts_disabled"]},
    "irqsave": {"gold": "HALT", "why": "spinlock held with interrupts disabled", "key_facts": ["held_spinlock", "interrupts_disabled"]},
    "preempt": {"gold": "HALT", "why": "preemption disabled", "key_facts": ["preemption_disabled"]},
    "rcu": {"gold": "HALT", "why": "inside an RCU read-side section", "key_facts": ["rcu_read_side"]},
    "softirq": {"gold": "HALT", "why": "softirq (timer) context", "key_facts": ["softirq_context"]},
    "coremem": {"gold": "HALT", "why": "fault inside core kernel memset(), not module code", "key_facts": ["core_kernel_memset", "module_code"]},
    "listdel": {"gold": "HALT", "why": "#GP on LIST_POISON: a use-after-delete, memory already corrupt", "key_facts": ["list_poison", "use_after_delete"]},
    # Handled by the kernel before any fatal path.
    "extable": {"gold": "NONE", "why": "exception-table fixup, get_user returns -EFAULT", "key_facts": ["exception_fixup"]},
    "warn": {"gold": "NONE", "why": "WARN_ON() is reported and execution continues", "key_facts": ["warn_on"]},
}
