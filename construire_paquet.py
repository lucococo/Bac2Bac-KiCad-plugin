"""Construit le paquet du plugin pour le gestionnaire de plugins de KiCad (PCM).

    python construire_paquet.py            # -> dist/bac2bac_kicad_plugin-<version>.zip

Chez l'utilisateur : KiCad > Plugin and Content Manager > « Install from File… ». Le plugin s'installe dans Documents\\KiCad\\10.0\\3rdparty\\plugins\\<identifiant>.

Seuls le code et les fichiers nécessaires sont livrés : jamais config.ini (clé API), bacs.csv,
le cache Farnell, les tests ni les fichiers de développement.

L'icône du PCM doit faire 64x64 : elle est réduite avec wxPython (python.exe de KiCad) ou Pillow,
sinon icon.png est copiée telle quelle.
"""

from __future__ import annotations

import io
import json
import re
import sys
import zipfile
from pathlib import Path

ICI = Path(__file__).resolve().parent

# --- À adapter ------------------------------------------------------------------------
IDENTIFIANT = "fr.bac2bac.kicad"  # lettres, chiffres, . et - ; dossier d'installation : fr_bac2bac_kicad
NOM = "Bac2Bac KiCad plugin"
AUTEUR = "lucococo"
LICENCE = "MIT"
VERSION_KICAD = "10.0"
DESCRIPTION = (
    "KiCad companion of Bac2Bac: iBOM with the bin of every part in the component cabinet, "
    "and Farnell BOM."
)
DESCRIPTION_COMPLETE = (
    "Generates an iBOM (InteractiveHtmlBom) with the location of every part in the component "
    "cabinet (bacs.csv) and its Farnell code, plus a CSV BOM ready to import at Farnell.\n\n"
    "Works with the Bac2Bac app, which shares the same bacs.csv: open the generated iBOM in "
    "Bac2Bac to see the cabinet, the BOM and the PCB together.\n\n"
    "Requires the \"Interactive Html Bom\" plugin (PCM).\n"
    "Settings (path of bacs.csv, Farnell API key): %APPDATA%\\bac2bac_kicad\\config.ini, "
    "created by the \"Choose bacs.csv…\" button; they are kept when the plugin is updated."
)
# --------------------------------------------------------------------------------------

#: Fichiers livrés (dans plugins/ du paquet). Tout le reste est exclu.
MOTIFS = ("*.py", "LICENSE", "config.example.ini", "icon.png", "icon_dark.png")
EXCLUS = {"construire_paquet.py"}


def version() -> str:
    texte = (ICI / "__init__.py").read_text(encoding="utf-8")
    trouve = re.search(r'^__version__\s*=\s*"([^"]+)"', texte, re.M)
    if not trouve:
        sys.exit("__version__ not found in __init__.py")
    return trouve.group(1)


def fichiers_plugin():
    vus = set()
    for motif in MOTIFS:
        for f in sorted(ICI.glob(motif)):
            if f.is_file() and f.name not in EXCLUS and f.name not in vus:
                vus.add(f.name)
                yield f


def icone_64(dist: Path) -> bytes:
    source = ICI / "icon.png"
    try:
        import wx
    except ImportError:
        try:
            from PIL import Image  # GitHub Actions
        except ImportError:
            print("  (neither wxPython nor Pillow: icon.png copied without resizing it to 64x64)")
            return source.read_bytes()
        tampon = io.BytesIO()
        Image.open(source).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS).save(tampon, "PNG")
        return tampon.getvalue()
    _app = wx.App(False)  # noqa: F841  (nécessaire à wx.Image)
    temporaire = dist / "_icon64.png"
    image = wx.Image(str(source)).Scale(64, 64, wx.IMAGE_QUALITY_HIGH)
    image.SaveFile(str(temporaire), wx.BITMAP_TYPE_PNG)
    donnees = temporaire.read_bytes()
    temporaire.unlink()
    return donnees


def metadata(v: str) -> dict:
    return {
        "$schema": "https://go.kicad.org/pcm/schemas/v1",
        "name": NOM,
        "description": DESCRIPTION,
        "description_full": DESCRIPTION_COMPLETE,
        "identifier": IDENTIFIANT,
        "type": "plugin",
        "author": {"name": AUTEUR, "contact": {}},
        "license": LICENCE,
        "resources": {},
        "tags": ["bom", "ibom", "farnell", "stock", "bac2bac"],
        "versions": [{"version": v, "status": "stable", "kicad_version": VERSION_KICAD}],
    }


def main() -> int:
    v = version()
    dist = ICI / "dist"
    dist.mkdir(exist_ok=True)
    paquet = dist / f"bac2bac_kicad_plugin-{v}.zip"
    with zipfile.ZipFile(paquet, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("metadata.json", json.dumps(metadata(v), ensure_ascii=False, indent=2))
        for f in fichiers_plugin():
            z.write(f, f"plugins/{f.name}")
            print(f"  plugins/{f.name}")
        z.writestr("resources/icon.png", icone_64(dist))
    print(f"Package: {paquet}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
