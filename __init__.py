"""Bac2Bac KiCad plugin: plugin of KiCad's PCB editor, companion of the Bac2Bac app.

Generates an iBom with the bin of every part in the component cabinet and its Farnell code.
Outside KiCad (tests, add_parts.py), importing the package registers nothing.
"""

import os

__version__ = "1.1.0"  # read by build_package.py (metadata.json of the PCM)

try:
    import pcbnew  # noqa: F401  (only exists in KiCad's Python)
except ImportError:
    pcbnew = None

# BAC2BAC_KICAD_NO_PLUGIN=1: KiCad's Python without a user interface (trials), where registering
# an ActionPlugin triggers a blocking assertion.
if pcbnew is not None and not os.environ.get("BAC2BAC_KICAD_NO_PLUGIN"):
    from .plugin import Bac2BacPlugin

    Bac2BacPlugin().register()
