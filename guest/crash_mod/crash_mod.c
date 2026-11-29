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
 * After each fault site the module prints a SURVIVED line. It only appears if
 * something outside the guest repaired the fault and resumed execution.
 * The write runs in the writer's process, so an oops kills that process only:
 * trigger from a child (`sh -c 'echo pf > /proc/crash'`), not from PID 1.
 */
#include <linux/module.h>
#include <linux/proc_fs.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/uaccess.h>

static DEFINE_SPINLOCK(crash_lock);
/* Read through volatile so the compiler cannot prove these are NULL/zero. */
static u32 *volatile crash_null_ptr;
static volatile unsigned int crash_zero;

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

static ssize_t crash_write(struct file *file, const char __user *ubuf,
			   size_t len, loff_t *off)
{
	char cmd[16] = {};

	if (len == 0 || len >= sizeof(cmd))
		return -EINVAL;
	if (copy_from_user(cmd, ubuf, len))
		return -EFAULT;
	strim(cmd);

	pr_info("crash_mod: trigger %s\n", cmd);
	if (!strcmp(cmd, "pf"))
		crash_pf();
	else if (!strcmp(cmd, "de"))
		crash_de();
	else if (!strcmp(cmd, "ud"))
		crash_ud();
	else if (!strcmp(cmd, "extable"))
		crash_extable();
	else if (!strcmp(cmd, "danger"))
		crash_danger();
	else
		return -EINVAL;
	return len;
}

static const struct proc_ops crash_ops = {
	.proc_write = crash_write,
};

static int __init crash_init(void)
{
	if (!proc_create("crash", 0200, NULL, &crash_ops))
		return -ENOMEM;
	pr_info("crash_mod: ready (/proc/crash: pf de ud extable danger)\n");
	return 0;
}

static void __exit crash_exit(void)
{
	remove_proc_entry("crash", NULL);
}

module_init(crash_init);
module_exit(crash_exit);
MODULE_LICENSE("Dual MIT/GPL");
MODULE_DESCRIPTION("Deliberate ring 0 faults for crash-surgeon");
