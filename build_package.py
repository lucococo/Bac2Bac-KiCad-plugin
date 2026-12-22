"""Builds the package for KiCad's Plugin and Content Manager (PCM).

    python build_package.py            # -> dist/bac2bac_kicad_plugin-<version>.zip

To install it: KiCad > Plugin and Content Manager > "Install from File…". The plugin goes to
Documents\\KiCad\\10.0\\3rdparty\\plugins\\<identifier>.

Only the code and the files it needs are included: never config.ini (API key), bacs.csv, the
Farnell cache, the tests or the development files.

The PCM icon must be 64x64: it is resized with wxPython (KiCad's python.exe) or Pillow, or else
icon.png is copied as it is.
"""

from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

# --- Package data ---------------------------------------------------------------------
IDENTIFIER = "fr.bac2bac.kicad"  # letters, digits, . and - ; installation folder: fr_bac2bac_kicad
NAME = "Bac2Bac KiCad plugin"
AUTHOR = "lucococo"
LICENSE = "MIT"
KICAD_VERSION = "10.0"
DESCRIPTION = (
    "KiCad companion of Bac2Bac: iBOM with the bin of every part in the component cabinet, "
    "and Farnell BOM."
)
FULL_DESCRIPTION = (
    "Generates an iBOM (InteractiveHtmlBom) with the location of every part in the component "
    "cabinet (bacs.csv) and its Farnell code, plus a CSV BOM ready to import at Farnell.\n\n"
    "Works with the Bac2Bac app, which shares the same bacs.csv: open the generated iBOM in "
    "Bac2Bac to see the cabinet, the BOM and the PCB together.\n\n"
    "Requires the \"Interactive Html Bom\" plugin (PCM).\n"
    "Settings (path of bacs.csv, Farnell API key): %APPDATA%\\bac2bac_kicad\\config.ini, "
    "created by the \"Choose bacs.csv…\" button; they are kept when the plugin is updated."
)
# --------------------------------------------------------------------------------------

#: Files included (in plugins/ of the package). Everything else is left out.
PATTERNS = ("*.py", "LICENSE", "config.example.ini", "icon.png", "icon_dark.png")
EXCLUDED = {"build_package.py"}


def version() -> str:
    text = (HERE / "__init__.py").read_text(encoding="utf-8")
    found = re.search(r'^__version__\s*=\s*"([^"]+)"', text, re.M)
    if not found:
        sys.exit("__version__ not found in __init__.py")
    return found.group(1)


def plugin_files():
    seen = set()
    for pattern in PATTERNS:
        for f in sorted(HERE.glob(pattern)):
            if f.is_file() and f.name not in EXCLUDED and f.name not in seen:
                seen.add(f.name)
                yield f


def icon_64(dist: Path) -> bytes:
    source = HERE / "icon.png"
    try:
        import wx
    except ImportError:
        try:
            from PIL import Image  # GitHub Actions
        except ImportError:
            print("  (neither wxPython nor Pillow: icon.png copied without resizing it to 64x64)")
            return source.read_bytes()
        buffer = io.BytesIO()
        Image.open(source).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS).save(buffer, "PNG")
        return buffer.getvalue()
    _app = wx.App(False)  # noqa: F841  (wx.Image needs it)
    temporary = dist / "_icon64.png"
    image = wx.Image(str(source)).Scale(64, 64, wx.IMAGE_QUALITY_HIGH)
    image.SaveFile(str(temporary), wx.BITMAP_TYPE_PNG)
    data = temporary.read_bytes()
    temporary.unlink()
    return data


def metadata(v: str) -> dict:
    return {
        "$schema": "https://go.kicad.org/pcm/schemas/v1",
        "name": NAME,
        "description": DESCRIPTION,
        "description_full": FULL_DESCRIPTION,
        "identifier": IDENTIFIER,
        "type": "plugin",
        "author": {"name": AUTHOR, "contact": {}},
        "license": LICENSE,
        "resources": {},
        "tags": ["bom", "ibom", "farnell", "stock", "bac2bac"],
        "versions": [{"version": v, "status": "stable", "kicad_version": KICAD_VERSION}],
    }


def main() -> int:
    v = version()
    dist = HERE / "dist"
    dist.mkdir(exist_ok=True)
    package_file = dist / f"bac2bac_kicad_plugin-{v}.zip"
    with zipfile.ZipFile(package_file, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("metadata.json", json.dumps(metadata(v), ensure_ascii=False, indent=2))
        for f in plugin_files():
            z.write(f, f"plugins/{f.name}")
            print(f"  plugins/{f.name}")
        z.writestr("resources/icon.png", icon_64(dist))
    print(f"Package: {package_file}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
