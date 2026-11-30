# M5: Proxmox observe-only runbook

## Result

VM `106` (`crash-surgeon-throwaway`) was created on `proxmox-host` with 2 vCPU,
2048 MiB RAM, a 16 GiB disk on `local-lvm`, and Ubuntu 24.04. It is stopped at
the end of this run and was not destroyed. Its debug stub listens only on the
host loopback interface. No `--patch` run was made against this VM.

The captured reports are:

- [pf](proxmox/pf.md): `PATCH_CANDIDATE`, advisory only.
- [danger](proxmox/danger.md): `HALT_FOR_DUMP`. `preempt_count=1` and
  `crash_lock` is held.
- [coremem](proxmox/coremem.md): `HALT_FOR_DUMP`. The fault is in kernel
  `memset`.

## VM configuration

These are the relevant lines from `/etc/pve/qemu-server/106.conf`:

```ini
agent: enabled=1
args: -gdb tcp:127.0.0.1:33333 -device vmcoreinfo
balloon: 0
boot: order=scsi0
cores: 2
ide2: local-lvm:vm-106-cloudinit,media=cdrom
memory: 2048
name: crash-surgeon-throwaway
onboot: 0
scsi0: local-lvm:vm-106-disk-0,discard=on,size=16G,ssd=1
scsihw: virtio-scsi-single
sockets: 1
```

The `vmcoreinfo` device lets QEMU include VMCOREINFO in its memory dump. The
guest boots kernel `6.8.0-117-generic` with `nokaslr`. That exact kernel's
uncompressed debug `vmlinux` and the module built against its headers are
required for symbolization.

## Prepare the guest

The guest has `build-essential`, matching headers and debug symbols,
`linux-modules-extra`, and `qemu-guest-agent`. The kernel has
`CONFIG_FW_CFG_SYSFS=m`, `CONFIG_KEXEC=y`, and `CONFIG_PROC_VMCORE=y`. Load the
firmware driver before a run:

```sh
sudo modprobe qemu_fw_cfg
```

`nokaslr` is set in `/etc/default/grub.d/50-cloudimg-settings.cfg`, alongside
the serial console settings. GRUB selects the matching 6.8.0-117 entry.
Verify with:

```sh
uname -r
grep -o nokaslr /proc/cmdline
```

Copy `crash_mod.c` and `Kbuild` into `~/crash_mod`, then build and load the
module against the running kernel:

```sh
cd ~/crash_mod
make -C /lib/modules/$(uname -r)/build M="$PWD" modules
sudo insmod crash_mod.ko
```

On the local host, place the matching `vmlinux` at `build/proxmox/vmlinux` and the
guest-built `crash_mod.ko` in `build/proxmox/`. Keep the `vmlinux` basename
exactly as shown because the Linux GDB helper reloads it by that name.

## Forward ports from the local host

The GDB stub and QMP socket stay on `proxmox-host`. The QMP socket is forwarded as
a local Unix socket. The guest SSH forward uses the DHCP address returned by
the guest agent, so no guest address is stored here. The controller and these
commands expect `proxmox-host` to be an SSH configuration alias for the
hypervisor.

```sh
GUEST_IP="$(ssh proxmox-host 'qm guest cmd 106 network-get-interfaces' |
  jq -r '.[] | .["ip-addresses"][] | select(.["ip-address-type"] == "ipv4") | .["ip-address"]' |
  head -n 1)"
rm -f /tmp/crash-surgeon-106.qmp
ssh -N \
  -L 127.0.0.1:33333:127.0.0.1:33333 \
  -L /tmp/crash-surgeon-106.qmp:/var/run/qemu-server/106.qmp \
  -L "127.0.0.1:2222:${GUEST_IP}:22" \
  proxmox-host
```

Keep the tunnel open in one terminal. Connect to the guest in another:

```sh
ssh -p 2222 -i ~/.ssh/id_ed25519 -l guest 127.0.0.1
```

## Run observe-only triage

Start the agent in one terminal. It attaches to the running VM and waits for a
fatal-path breakpoint:

```sh
.venv/bin/python agent/surgeon.py \
  --attach \
  --gdb 127.0.0.1:33333 \
  --qmp /tmp/crash-surgeon-106.qmp \
  --vmlinux build/proxmox/vmlinux \
  --module-dir build/proxmox \
  --trigger pf \
  --out build/proxmox/reports
```

From a second terminal, trigger the fault inside the guest:

```sh
ssh -p 2222 -i ~/.ssh/id_ed25519 -l guest 127.0.0.1 \
  'sudo sh -c "echo pf > /proc/crash"'
```

Use `danger` or `coremem` for the other recorded cases. The trigger name passed
to `--trigger` is report metadata. The matching command sent to `/proc/crash`
causes the fault. Attach mode rejects `--patch`.

While the guest is stopped at the breakpoint, the agent sends only
`query-status` and `dump-guest-memory` to the Proxmox-managed QMP socket. The
dump is written under `/var/tmp` on `proxmox-host`, compressed for SSH transfer,
analyzed locally with drgn, then deleted on both machines.

## Limitations

- This run covers Ubuntu 24.04 with kernel `6.8.0-117-generic`. KASLR must be
  disabled and the `vmlinux`, headers, and module must match the running kernel.
- `agent/gdb_helpers.py` loads the Linux GDB helper components needed for
  register access and module text symbols. Its module section indices match
  the 6.8 headers used here. Other kernel versions need verification.
- The attach report does not collect a serial log tail. It records GDB state,
  a QMP memory dump, and drgn's backtrace, task states, locks, and kernel log.
- The guest has 2 GiB RAM, so each uncompressed memory dump is about 2 GiB.
  Dumps are temporary and removed after analysis.
- `PATCH_CANDIDATE` is advisory. This run did not patch the guest. Core kernel
  faults and the held-lock `danger` case correctly halted for diagnosis.
