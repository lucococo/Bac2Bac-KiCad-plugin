"""Reads and writes config.ini.

The user's data (config.ini, Farnell cache, and bacs.csv if its path is relative) are in a user
folder, %APPDATA%/bac2bac_kicad, not in the plugin folder: KiCad's plugin manager (PCM) deletes
that one at each update. A config.ini already in the plugin folder (installed with a junction) is
still read.

The sections and keys were in French up to version 1.0: both names are read (see _KEYS).
"""

from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple, Union

PLUGIN_FOLDER = Path(__file__).resolve().parent

#: Names of the sections and keys of config.ini: English, then French (files of version 1.0).
_SECTIONS = {"stock": ("stock", "inventaire"), "parts": ("parts", "composants")}
_KEYS = {
    "path": ("path", "chemin"),
    "bins_per_drawer": ("bins_per_drawer", "bacs_par_tiroir"),
    "board_count": ("board_count", "nombre_cartes"),
    "output_folder": ("output_folder", "dossier_sortie"),
    "api_key": ("api_key", "cle_api"),
    "store": ("store", "magasin"),
    "excluded": ("excluded", "exclus"),
    "outside": ("outside", "hors_servante"),
}


def user_folder() -> Path:
    """Folder of the user's data (set BAC2BAC_KICAD_DIR to replace it)."""
    if os.environ.get("BAC2BAC_KICAD_DIR"):
        return Path(os.environ["BAC2BAC_KICAD_DIR"])
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "bac2bac_kicad"
    return Path.home() / ".config" / "bac2bac_kicad"


def old_user_folder() -> Path:
    """Folder of version 1.0 of the plugin, still used as long as the user has one."""
    return user_folder().with_name("servante_ibom")


def config_file() -> Path:
    """The config.ini in use: the one of the user folder, else the one of the old user folder
    (servante_ibom) or of the plugin folder, else the one (to be created) of the user folder."""
    user_file = user_folder() / "config.ini"
    old_files = (old_user_folder() / "config.ini", PLUGIN_FOLDER / "config.ini")
    if not user_file.exists():
        for old in old_files:
            if old.exists():
                return old
    return user_file


def farnell_cache_path() -> Path:
    """Cache of the API answers, next to the config.ini in use."""
    return config_file().parent / "farnell_cache.json"


@dataclass
class Config:
    stock_path: Path
    bins_per_drawer: int = 42
    board_count: int = 1
    farnell_api_key: str = ""
    farnell_store: str = "fr.farnell.com"
    output_folder: str = "bom"  # relative to the folder of the PCB
    ibom_path: str = ""  # empty = found automatically (iBom of the PCM)
    kicad_python: str = ""  # empty = found automatically
    #: Reference prefixes ignored everywhere (window, Farnell BOM, iBom): test points.
    excluded_prefixes: Tuple[str, ...] = ("TP",)
    #: Prefixes never kept in the cabinet (always in BOARD), but still in the iBom and in the
    #: Farnell BOM: connectors.
    outside_prefixes: Tuple[str, ...] = ("J",)


def _prefixes(text: str) -> Tuple[str, ...]:
    '''"TP, MH" -> ("TP", "MH"); "TP*" is accepted (as in iBom's blacklist).'''
    return tuple(dict.fromkeys(p.rstrip("*").upper() for p in re.split(r"[\s,;]+", text) if p.rstrip("*")))


def load_config(file: Optional[Union[str, Path]] = None) -> Config:
    if file is None:
        file = config_file()
    file = Path(file)
    base = file.parent  # relative paths: from the folder of config.ini
    if not file.exists():
        # No config.ini yet: values of the example, paths relative to the intended folder.
        file = _example(file)
    cp = configparser.ConfigParser(interpolation=None)
    cp.read(file, encoding="utf-8")

    path = Path(os.path.expandvars(_get(cp, "stock", "path", "bacs.csv")))
    if not path.is_absolute():
        path = base / path
    return Config(
        stock_path=path,
        bins_per_drawer=int(_get(cp, "stock", "bins_per_drawer", "42")),
        board_count=int(_get(cp, "bom", "board_count", "1")),
        farnell_api_key=_get(cp, "farnell", "api_key"),
        farnell_store=_get(cp, "farnell", "store", "fr.farnell.com"),
        output_folder=_get(cp, "bom", "output_folder", "bom") or "bom",
        ibom_path=_get(cp, "ibom", "path"),
        kicad_python=_get(cp, "ibom", "python"),
        excluded_prefixes=_prefixes(_get(cp, "parts", "excluded", "TP")),
        outside_prefixes=_prefixes(_get(cp, "parts", "outside", "J")),
    )


def _get(cp: configparser.ConfigParser, section: str, key: str, default: str = "") -> str:
    """Value of a setting, under its English or its French name."""
    for s in _SECTIONS.get(section, (section,)):
        for k in _KEYS.get(key, (key,)):
            if cp.has_option(s, k):
                return cp.get(s, k).strip()
    return default


def _example(file: Path) -> Path:
    """The config.example.ini next to `file`, else the one of the plugin."""
    neighbour = file.parent / "config.example.ini"
    return neighbour if neighbour.exists() else PLUGIN_FOLDER / "config.example.ini"


def save_stock_path(
    path: Union[str, Path], file: Optional[Union[str, Path]] = None
) -> Path:
    """Writes the path of bacs.csv in the [stock] section of config.ini.

    Line by line: comments, other settings and line endings are kept, and an existing key keeps
    its name, also the French one. If config.ini does not exist, it is created (with its folder)
    from config.example.ini.
    The path is saved relative to the folder of the file if it is inside, absolute otherwise.
    Returns the file written.
    """
    file = Path(file) if file is not None else config_file()
    source = file if file.exists() else _example(file)
    text = source.read_bytes().decode("utf-8-sig") if source.exists() else ""
    newline = "\r\n" if "\r\n" in text else "\n"

    path = Path(path).resolve()
    try:
        value = path.relative_to(file.parent.resolve()).as_posix()
    except ValueError:
        value = str(path)
    new_line = f"path = {value}"

    lines = text.splitlines()
    section, section_start, done = None, None, False
    for i, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            if section in _SECTIONS["stock"] and not done:
                break  # end of [stock] without a path
            section = stripped[1:-1].strip().lower()
            if section in _SECTIONS["stock"]:
                section_start = i
            continue
        if section in _SECTIONS["stock"] and not stripped.startswith((";", "#")):
            key = stripped.split("=", 1)[0].split(":", 1)[0].strip().lower()
            if key in _KEYS["path"] and ("=" in stripped or ":" in stripped):
                lines[i] = f"{key} = {value}"
                done = True
                break
    if not done:
        if section_start is None:
            if lines and lines[-1].strip():
                lines.append("")
            lines += ["[stock]", new_line]
        else:
            lines.insert(section_start + 1, new_line)

    file.parent.mkdir(parents=True, exist_ok=True)
    with open(file, "w", encoding="utf-8", newline="") as f:
        f.write(newline.join(lines) + newline)
    return file
