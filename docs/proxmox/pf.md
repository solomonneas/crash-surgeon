# Crash report: pf

- **Verdict (advisory, nothing applied):** `PATCH_CANDIDATE`
  - module text, task context, preemption enabled, simple single instruction
- **Suggested patch:** 6 x 0x90 (skip the faulting store)

## Fault

- Hook: `page_fault_oops`, message: page fault in kernel mode
- Fault address: `0x0`, error code `0x2`
- Location: `crash_pf + 20`
- Source: Line 59 of "~/crash_mod/crash_mod.c"
- Instruction bytes: `c7 00 ef be ad de`
- Effective address: `0x0 (rax=0x0)`, writes memory: True

```
0xffffffffc0852434: mov dword ptr [rax], 0xdeadbeef
0xffffffffc085243a: mov rbp, rsp
0xffffffffc085243d: call 0xffffffff811b6cb0
0xffffffffc0852442: pop rbp
```

## Context

| Field | Value |
|---|---|
| cs | `0x10` |
| cpl | `0` |
| irqs_enabled_at_fault | `True` |
| preempt_count_raw | `0x80000000` |
| preempt_count | `0` |
| preempt_count_source | `pcpu_hot.preempt_count` |
| in_softirq | `False` |
| in_hardirq | `False` |
| in_nmi | `False` |
| in_module | `True` |
| task | `sh` |
| pid | `7809` |

## Saved registers (pt_regs)

```
   ip=0xffffffffc0852434     sp=0xffffc90000787cf8  flags=0x10246                cs=0x10
   ss=0x18                   ax=0x0                    bx=0x0                    cx=0x0
   dx=0x0                    si=0x0                    di=0xffffffffc0861123     bp=0xffffc90000787d30
   r8=0x0                    r9=0x0                   r10=0x0                   r11=0x0
  r12=0x3                   r13=0xffff888006cdc800    r14=0xffffc90000787df8    r15=0x5ea4fb9106a0
```

## Stack scan (heuristic, like the `?` lines in an oops)

```
sp+0x08: 0xffffffffc0852735 crash_write + 197
sp+0x40: 0xffffffff815b7539 proc_reg_write + 105
sp+0x60: 0xffffffff814f550d vfs_write + 253
sp+0x70: 0xffffffff8142f5f3 do_anonymous_page + 419
sp+0xb8: 0xffffffff8143067b handle_pte_fault + 459
```

## Faulting-context backtrace (drgn, from pt_regs)

```
#0  crash_pf (~/crash_mod/crash_mod.c:59)
#1  crash_write (~/crash_mod/crash_mod.c:224)
#2  pde_write (/build/linux-ygbgkt/linux-6.8.0/fs/proc/inode.c:334)
#3  proc_reg_write (/build/linux-ygbgkt/linux-6.8.0/fs/proc/inode.c:346)
#4  vfs_write (/build/linux-ygbgkt/linux-6.8.0/fs/read_write.c:588)
#5  ksys_write (/build/linux-ygbgkt/linux-6.8.0/fs/read_write.c:643)
#6  __do_sys_write (/build/linux-ygbgkt/linux-6.8.0/fs/read_write.c:655)
#7  __se_sys_write (/build/linux-ygbgkt/linux-6.8.0/fs/read_write.c:652)
#8  __x64_sys_write (/build/linux-ygbgkt/linux-6.8.0/fs/read_write.c:652)
#9  x64_sys_call (./arch/x86/include/generated/asm/syscalls_64.h:2)
#10 do_syscall_x64 (/build/linux-ygbgkt/linux-6.8.0/arch/x86/entry/common.c:47)
#11 do_syscall_64 (/build/linux-ygbgkt/linux-6.8.0/arch/x86/entry/common.c:78)
#12 entry_SYSCALL_64 (/build/linux-ygbgkt/linux-6.8.0/arch/x86/entry/entry_64.S:121)
```

## Spinlocks in `crash_mod`

- `crash_lock` (spinlock_t): **free**

## Tasks

- States: {'sleeping': 153, 'running': 1}
- Uninterruptible (D state, often benign kworkers): none

## Kernel log at the fault (from the dump)

```
[  912.360567] FS:  000070d88195a740(0000) GS:ffff88807dc00000(0000) knlGS:0000000000000000
[  912.360932] CS:  0010 DS: 0000 ES: 0000 CR0: 0000000080050033
[  912.361208] CR2: 0000000000000000 CR3: 0000000005fca004 CR4: 0000000000f70ef0
[  912.361542] PKRU: 55555554
[  912.361703] note: sh[2708] exited with irqs disabled
[  964.211479] crash_mod: trigger pf
```

Memory dump: `build/dumps/20261129-085839-pf.vmcore` (2048 MiB in 119.0s, VM status `debug`), deleted after analysis

## Timings

- boot_to_fault: 5.55s
- gdb_evidence: 5.91s
- dump_and_drgn: 0.27s
