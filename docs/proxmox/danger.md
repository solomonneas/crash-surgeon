# Crash report: danger

- **Verdict (advisory, nothing applied):** `HALT_FOR_DUMP`
  - preempt_count=1 (lock held or preemption disabled)
  - drgn: spinlock crash_lock is held

## Fault

- Hook: `page_fault_oops`, message: page fault in kernel mode
- Fault address: `0x0`, error code `0x2`
- Location: `crash_danger + 35`
- Source: Line 87 of "~/crash_mod/crash_mod.c"
- Instruction bytes: `c7 00 de c0 ad 0b`
- Effective address: `0x0 (rax=0x0)`, writes memory: True

```
0xffffffffc0852353: mov dword ptr [rax], 0xbadc0de
0xffffffffc0852359: call 0xffffffff82265520
0xffffffffc085235e: mov rdi, 0xffffffffc08612f0
0xffffffffc0852365: call 0xffffffff811b6cb0
```

## Context

| Field | Value |
|---|---|
| cs | `0x10` |
| cpl | `0` |
| irqs_enabled_at_fault | `True` |
| preempt_count_raw | `0x80000001` |
| preempt_count | `1` |
| preempt_count_source | `pcpu_hot.preempt_count` |
| in_softirq | `False` |
| in_hardirq | `False` |
| in_nmi | `False` |
| in_module | `True` |
| task | `sh` |
| pid | `7899` |

## Saved registers (pt_regs)

```
   ip=0xffffffffc0852353     sp=0xffffc900007a7c48  flags=0x10246                cs=0x10
   ss=0x18                   ax=0x0                    bx=0x40                   cx=0x0
   dx=0x0                    si=0x0                    di=0xffffffffc085e6e0     bp=0xffffc900007a7c48
   r8=0x0                    r9=0x0                   r10=0x0                   r11=0x0
  r12=0x7                   r13=0xffff88800aa30f00    r14=0xffffc900007a7d48    r15=0x595d46b656a0
```

## Stack scan (heuristic, like the `?` lines in an oops)

```
sp+0x08: 0xffffffffc0852735 crash_write + 197
sp+0x40: 0xffffffff815b7539 proc_reg_write + 105
sp+0x60: 0xffffffff814f550d vfs_write + 253
sp+0xa8: 0xffffffff814ceb26 __mod_lruvec_state + 54
```

## Faulting-context backtrace (drgn, from pt_regs)

```
#0  crash_danger (~/crash_mod/crash_mod.c:87)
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

- `crash_lock` (spinlock_t): **HELD**

## Tasks

- States: {'sleeping': 152, 'running': 1}
- Uninterruptible (D state, often benign kworkers): none

## Kernel log at the fault (from the dump)

```
[  964.233654] FS:  000074582c79d740(0000) GS:ffff88807dc00000(0000) knlGS:0000000000000000
[  964.234031] CS:  0010 DS: 0000 ES: 0000 CR0: 0000000080050033
[  964.234297] CR2: 0000000000000000 CR3: 00000000051d0004 CR4: 0000000000f70ef0
[  964.234615] PKRU: 55555554
[  964.234770] note: sh[7809] exited with irqs disabled
[  984.942114] crash_mod: trigger danger
```

Memory dump: `build/dumps/20261129-090106-danger.vmcore` (2048 MiB in 86.38s, VM status `debug`), deleted after analysis

## Timings

- boot_to_fault: 5.66s
- gdb_evidence: 5.84s
- dump_and_drgn: 0.26s
