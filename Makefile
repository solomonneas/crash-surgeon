.PHONY: all fetch kernel initramfs smoke gdb-smoke run clean
all: kernel initramfs
fetch:
	scripts/fetch-kernel.sh
kernel: fetch
	scripts/build-kernel.sh
initramfs:
	scripts/build-initramfs.sh
smoke:
	scripts/smoke.sh
gdb-smoke:
	for t in pf de ud; do scripts/gdb-smoke.sh $$t || exit 1; done
run:
	scripts/run-qemu.sh
clean:
	rm -rf build
	$(MAKE) -C guest/crash_mod -f /dev/null clean 2>/dev/null; rm -f guest/crash_mod/*.ko guest/crash_mod/*.o guest/crash_mod/*.mod*
