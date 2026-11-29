"""Load the Linux GDB helpers used by crash-surgeon, omitting optional lx-mounts."""
from __future__ import print_function

import sys
from pathlib import Path
import gdb
import types

sys.path.insert(0, str(Path(__file__).resolve().parent.parent /
                       "build/kernel/scripts/gdb"))

# Ubuntu's vmlinux omits several enum constants that the upstream helper
# template eagerly parses. The attach path only needs these module section IDs.
constants = types.ModuleType("linux.constants")
constants.LX_CONFIG_DEBUG_INFO_REDUCED = 0
constants.LX_MOD_TEXT = 0
constants.LX_MOD_RO_AFTER_INIT = 3
sys.modules["linux.constants"] = constants

import linux.utils  # noqa: E402
import linux.modules  # noqa: E402
import linux.symbols  # noqa: E402
import linux.tasks  # noqa: E402
import linux.cpus  # noqa: E402

def _module_text_only(self, module, module_addr):
    # The distro's module section table can contain GDB-only aliases such as
    # <fixed_percpu_data>. crash-surgeon needs module text symbols, not data.
    return module_addr

linux.symbols.LxSymbols._section_arguments = _module_text_only
