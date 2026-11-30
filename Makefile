.PHONY: all fetch kernel initramfs smoke gdb-smoke report check run clean temple-fetch temple-install temple-check temple-experiment-check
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
T ?= pf
.venv/.stamp: requirements.txt
	python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt
	touch $@
report: .venv/.stamp
	.venv/bin/python agent/surgeon.py --trigger $(T)
check: .venv/.stamp
	.venv/bin/python agent/check.py
run:
	scripts/run-qemu.sh
temple-fetch:
	scripts/temple-fetch.sh
temple-install: temple-fetch .venv/.stamp
	.venv/bin/python agent/temple.py install
temple-check: temple-fetch .venv/.stamp
	.venv/bin/python agent/temple_check.py
temple-experiment-check: temple-fetch .venv/.stamp
	.venv/bin/python agent/temple_experiment_check.py
clean:
	rm -rf build
	$(MAKE) -C guest/crash_mod -f /dev/null clean 2>/dev/null; rm -f guest/crash_mod/*.ko guest/crash_mod/*.o guest/crash_mod/*.mod*
