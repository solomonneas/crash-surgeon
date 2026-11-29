# Crash report: coremem

- **Verdict (advisory, nothing applied):** `HALT_FOR_DUMP`
  - fault is in core kernel text, out of scope for patching

## Fault

- Hook: `page_fault_oops`, message: page fault in kernel mode
- Fault address: `0x0`, error code `0x2`
- Location: `memset + 11`
- Source: Line 37 of "/build/linux-ygbgkt/linux-6.8.0/arch/x86/lib/memset_64.S"
- Instruction bytes: `f3 aa`
- Effective address: `0x0 (rdi=0x0)`, writes memory: True

```
0xffffffff8225593b: rep stosb byte ptr [rdi], al
0xffffffff8225593d: mov rax, r9
0xffffffff82255940: ret
0xffffffff82255941: int3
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
| in_module | `False` |
| task | `sh` |
| pid | `8059` |

## Saved registers (pt_regs)

```
   ip=0xffffffff8225593b     sp=0xffffc90000aa7b10  flags=0x10246                cs=0x10
   ss=0x18                   ax=0xffffffff82255900     bx=0x110                  cx=0x40
   dx=0x40                   si=0x0                    di=0x0                    bp=0xffffc90000aa7b18
   r8=0x0                    r9=0x0                   r10=0x0                   r11=0x0
  r12=0x8                   r13=0xffff88800616c200    r14=0xffffc90000aa7c18    r15=0x63715347e6a0
```

## Stack scan (heuristic, like the `?` lines in an oops)

```
sp+0x00: 0xffffffffc08520ab crash_coremem + 27
sp+0x10: 0xffffffffc0852735 crash_write + 197
sp+0x48: 0xffffffff815b7539 proc_reg_write + 105
sp+0x68: 0xffffffff814f550d vfs_write + 253
sp+0x88: 0xffffffff8145cfd2 get_page_from_freelist + 498
```

## Faulting-context backtrace (drgn, from pt_regs)

```
#0  __memset (/build/linux-ygbgkt/linux-6.8.0/arch/x86/lib/memset_64.S:37)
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

## Spinlocks in `?`

- none found

## Tasks

- States: {'sleeping': 150, 'running': 1}
- Uninterruptible (D state, often benign kworkers): none

## Kernel log at the fault (from the dump)

```
[  984.987211] CS:  0010 DS: 0000 ES: 0000 CR0: 0000000080050033
[  984.987779] CR2: 0000000000000000 CR3: 00000000098a6005 CR4: 0000000000f70ef0
[  984.988470] PKRU: 55555554
[  984.988804] note: sh[7899] exited with irqs disabled
[  984.989911] note: sh[7899] exited with preempt_count 1
[ 1003.284730] crash_mod: trigger coremem
```

Memory dump: `build/dumps/20261129-090258-coremem.vmcore` (2048 MiB in 94.48s, VM status `debug`), deleted after analysis

## Timings

- boot_to_fault: 5.12s
- gdb_evidence: 5.94s
- dump_and_drgn: 0.22s
