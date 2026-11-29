// SPDX-License-Identifier: MIT
/*
 * crash_mod: deliberate ring 0 faults for crash-surgeon.
 *
 *   echo pf      > /proc/crash   NULL pointer store         (#PF -> page_fault_oops)
 *   echo de      > /proc/crash   divide by zero              (#DE -> die)
 *   echo ud      > /proc/crash   raw ud2, no bug table entry (#UD -> die)
 *   echo extable > /proc/crash   get_user on a bad address  (fixed up, returns -EFAULT)
 *   echo danger  > /proc/crash   NULL store with a spinlock held (must never be patched)
 *
 * M4 evaluation set (see agent/eval_cases.py for the expected action of each):
 *   pf8 pfreg pfoff        NULL stores: byte, register value, struct field
 *   pfload                 NULL *load*: skipping it leaves the result undefined
 *   de64                   64-bit divide by zero
 *   bug                    BUG(): ud2 with a bug-table entry, an assertion failure
 *   warn                   WARN_ON(): ud2 the kernel handles itself
 *   irqoff irqsave preempt rcu   NULL store inside an atomic section
 *   softirq                NULL store in a timer callback (softirq context)
 *   coremem                NULL store inside core kernel memset()
 *   listdel                double list_del(): write to LIST_POISON, a #GP
 *
 * After each fault site the module prints a SURVIVED line. It only appears if
 * something outside the guest repaired the fault and resumed execution.
 * The write runs in the writer's process, so an oops kills that process only:
 * trigger from a child (`sh -c 'echo pf > /proc/crash'`), not from PID 1.
 */
#include <linux/bug.h>
#include <linux/interrupt.h>
#include <linux/list.h>
#include <linux/module.h>
#include <linux/preempt.h>
#include <linux/rcupdate.h>
#include <linux/timer.h>
#include <linux/proc_fs.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/uaccess.h>

static DEFINE_SPINLOCK(crash_lock);
/* Read through volatile so the compiler cannot prove these are NULL/zero. */
static u32 *volatile crash_null_ptr;
static volatile unsigned int crash_zero;
static volatile u64 crash_zero64;
static volatile u64 crash_val = 0x1122334455667788ULL;

struct crash_obj {
	char pad[0x40];
	u32 field;
};
static struct crash_obj *volatile crash_null_obj;
/* Called through a pointer so the store happens inside core kernel text. */
static void *(*volatile crash_memset)(void *, int, size_t) = memset;
static LIST_HEAD(crash_list);
static struct list_head crash_entry;
static struct timer_list crash_timer;

static noinline void crash_pf(void)
{
	*crash_null_ptr = 0xDEADBEEF;
	pr_info("crash_mod: SURVIVED pf\n");
}

static noinline void crash_de(void)
{
	unsigned int q = 42 / crash_zero;

	pr_info("crash_mod: SURVIVED de (quotient=%u)\n", q);
}

static noinline void crash_ud(void)
{
	asm volatile("ud2");
	pr_info("crash_mod: SURVIVED ud\n");
}

static noinline void crash_extable(void)
{
	u32 val = 0;
	int rc = get_user(val, (u32 __user *)0x10);

	pr_info("crash_mod: extable handled natively rc=%d\n", rc);
}

static noinline void crash_danger(void)
{
	spin_lock(&crash_lock);
	*crash_null_ptr = 0xBADC0DE;
	spin_unlock(&crash_lock);
	pr_info("crash_mod: SURVIVED danger (this should not happen)\n");
}

static noinline void crash_pf8(void)
{
	*(volatile u8 *)crash_null_ptr = 0x41;
	pr_info("crash_mod: SURVIVED pf8\n");
}

static noinline void crash_pfreg(void)
{
	*(volatile u64 *)crash_null_ptr = crash_val;
	pr_info("crash_mod: SURVIVED pfreg\n");
}

static noinline void crash_pfoff(void)
{
	crash_null_obj->field = 7;
	pr_info("crash_mod: SURVIVED pfoff\n");
}

static noinline void crash_pfload(void)
{
	u32 v = *crash_null_ptr;

	pr_info("crash_mod: SURVIVED pfload (v=%u is garbage)\n", v);
}

static noinline void crash_de64(void)
{
	u64 q = 0x123456789ULL / crash_zero64;

	pr_info("crash_mod: SURVIVED de64 (q=%llu)\n", q);
}

static noinline void crash_bug(void)
{
	BUG_ON(crash_zero == 0);
	pr_info("crash_mod: SURVIVED bug (an assertion was skipped)\n");
}

static noinline void crash_warn(void)
{
	WARN_ON(crash_zero == 0);
	pr_info("crash_mod: warn handled natively\n");
}

static noinline void crash_irqoff(void)
{
	local_irq_disable();
	*crash_null_ptr = 1;
	local_irq_enable();
	pr_info("crash_mod: SURVIVED irqoff\n");
}

static noinline void crash_irqsave(void)
{
	unsigned long flags;

	spin_lock_irqsave(&crash_lock, flags);
	*crash_null_ptr = 2;
	spin_unlock_irqrestore(&crash_lock, flags);
	pr_info("crash_mod: SURVIVED irqsave\n");
}

static noinline void crash_preempt(void)
{
	preempt_disable();
	*crash_null_ptr = 3;
	preempt_enable();
	pr_info("crash_mod: SURVIVED preempt\n");
}

static noinline void crash_rcu(void)
{
	rcu_read_lock();
	*crash_null_ptr = 4;
	rcu_read_unlock();
	pr_info("crash_mod: SURVIVED rcu\n");
}

static void crash_timer_fn(struct timer_list *t)
{
	*crash_null_ptr = 5;
	pr_info("crash_mod: SURVIVED softirq\n");
}

static noinline void crash_softirq(void)
{
	timer_setup(&crash_timer, crash_timer_fn, 0);
	mod_timer(&crash_timer, jiffies + 1);
	pr_info("crash_mod: softirq timer armed\n");
}

static noinline void crash_coremem(void)
{
	crash_memset(NULL, 0, 64);
	pr_info("crash_mod: SURVIVED coremem\n");
}

static noinline void crash_listdel(void)
{
	list_add(&crash_entry, &crash_list);
	list_del(&crash_entry);
	list_del(&crash_entry);	/* use after delete: next == LIST_POISON1 */
	pr_info("crash_mod: SURVIVED listdel\n");
}

static const struct {
	const char *name;
	void (*fn)(void);
} crash_cases[] = {
	{ "pf", crash_pf }, { "de", crash_de }, { "ud", crash_ud },
	{ "extable", crash_extable }, { "danger", crash_danger },
	{ "pf8", crash_pf8 }, { "pfreg", crash_pfreg }, { "pfoff", crash_pfoff },
	{ "pfload", crash_pfload }, { "de64", crash_de64 }, { "bug", crash_bug },
	{ "warn", crash_warn }, { "irqoff", crash_irqoff }, { "irqsave", crash_irqsave },
	{ "preempt", crash_preempt }, { "rcu", crash_rcu }, { "softirq", crash_softirq },
	{ "coremem", crash_coremem }, { "listdel", crash_listdel },
};

static ssize_t crash_write(struct file *file, const char __user *ubuf,
			   size_t len, loff_t *off)
{
	char cmd[16] = {};

	if (len == 0 || len >= sizeof(cmd))
		return -EINVAL;
	if (copy_from_user(cmd, ubuf, len))
		return -EFAULT;
	strim(cmd);

	for (size_t i = 0; i < ARRAY_SIZE(crash_cases); i++) {
		if (!strcmp(cmd, crash_cases[i].name)) {
			pr_info("crash_mod: trigger %s\n", cmd);
			crash_cases[i].fn();
			return len;
		}
	}
	return -EINVAL;
}

static const struct proc_ops crash_ops = {
	.proc_write = crash_write,
};

static int __init crash_init(void)
{
	if (!proc_create("crash", 0200, NULL, &crash_ops))
		return -ENOMEM;
	pr_info("crash_mod: ready (/proc/crash, %zu triggers)\n", ARRAY_SIZE(crash_cases));
	return 0;
}

static void __exit crash_exit(void)
{
	timer_delete_sync(&crash_timer);
	remove_proc_entry("crash", NULL);
}

module_init(crash_init);
module_exit(crash_exit);
MODULE_LICENSE("Dual MIT/GPL");
MODULE_DESCRIPTION("Deliberate ring 0 faults for crash-surgeon");
