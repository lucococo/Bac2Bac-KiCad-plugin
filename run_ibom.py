"""Runs InteractiveHtmlBom (iBom) in another process, with its command line.

iBom is the PCM plugin (KiCad's 3rdparty folder); it runs with KiCad's Python.
The user's settings (ibom.config.ini of the project, else config.ini of iBom) are kept with
--use-ini; only the options that the plugin needs are set.
"""

from __future__ import annotations

import configparser
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from .bom_export import IBOM_DNP_FIELD, IBOM_FIELDS

PCM_IBOM_FOLDER = "org_openscopeproject_InteractiveHtmlBom"
IBOM_SCRIPT = "generate_interactive_bom.py"


class IbomError(RuntimeError):
    pass


def documents_folders() -> List[Path]:
    """Windows Documents folder (often redirected to OneDrive), then ~/Documents."""
    folders = []
    if os.name == "nt":
        try:
            import ctypes

            buffer = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, buffer) == 0:  # CSIDL_PERSONAL
                folders.append(Path(buffer.value))
        except (AttributeError, OSError):
            pass
    folders.append(Path.home() / "Documents")
    return list(dict.fromkeys(folders))


def find_ibom(config_path: str = "") -> Path:
    """Path of generate_interactive_bom.py: config.ini, else KiCad's 3rdparty folder."""
    candidates = []
    if config_path:
        p = Path(config_path)
        candidates.append(p / IBOM_SCRIPT if p.is_dir() else p)
    for variable in ("KICAD10_3RD_PARTY", "KICAD9_3RD_PARTY"):
        if os.environ.get(variable):
            candidates.append(Path(os.environ[variable]) / "plugins" / PCM_IBOM_FOLDER / IBOM_SCRIPT)
    for documents in documents_folders():
        for version in ("10.0", "9.0"):
            candidates.append(
                documents / "KiCad" / version / "3rdparty" / "plugins" / PCM_IBOM_FOLDER / IBOM_SCRIPT
            )
    for c in candidates:
        if c.is_file():
            return c
    raise IbomError(
        "iBom not found. Install \"Interactive Html Bom\" with KiCad's Plugin and Content Manager, "
        "or set the path of generate_interactive_bom.py in config.ini "
        "(section [ibom], key path)."
    )


def find_python(config_path: str = "") -> Path:
    """KiCad's Python (the one with pcbnew). In KiCad, sys.executable is kicad.exe or pcbnew.exe:
    python.exe is in the same bin folder."""
    candidates = []
    if config_path:
        candidates.append(Path(config_path))
    executable = Path(sys.executable)
    if executable.name.lower().startswith("python"):
        candidates.append(executable)
    candidates.append(executable.parent / "python.exe")
    candidates.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "KiCad" / "10.0" / "bin" / "python.exe")
    candidates.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad" / "10.0" / "bin" / "python.exe")
    for c in candidates:
        if c.is_file():
            return c
    raise IbomError(
        "KiCad's Python not found: set it in config.ini (section [ibom], key python)."
    )


def ini_blacklist(pcb: Path, script: Path) -> List[str]:
    """The user's blacklist, read from the ini file that iBom uses with --use-ini:
    ibom.config.ini of the project, else config.ini of iBom."""
    for ini in (Path(pcb).parent / "ibom.config.ini", Path(script).parent / "config.ini"):
        if ini.is_file():
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read(ini, encoding="utf-8")
            except (configparser.Error, UnicodeDecodeError):
                return []
            text = cp.get("general", "component_blacklist", fallback="")
            return [b.strip() for b in text.split(",") if b.strip()]
    return []


def ibom_command(
    python: Path,
    script: Path,
    pcb: Path,
    extra_data: Path,
    output_folder: Path,
    file_name: str,
    excluded_prefixes: Iterable[str] = (),
) -> List[str]:
    """iBom command line (does not open the browser: the plugin does it).

    `excluded_prefixes` ("TP"…) are added to the user's blacklist: --blacklist replaces the one of
    the ini file, so it is copied here.
    """
    shown_fields = ["Value", "Footprint"] + IBOM_FIELDS
    group_fields = ["Value", "Footprint", "Bin", "Farnell"]
    blacklist = []
    if excluded_prefixes:
        blacklist = ini_blacklist(pcb, script)
        blacklist += [f"{p}*" for p in excluded_prefixes if f"{p}*" not in blacklist]
    blacklist_options = ["--blacklist", ",".join(blacklist)] if blacklist else []
    return [
        str(python), str(script), str(pcb),
        "--use-ini",
        "--no-browser",
        "--extra-data-file", str(extra_data),
        "--show-fields", ",".join(shown_fields),
        "--group-fields", ",".join(group_fields),
        "--dnp-field", IBOM_DNP_FIELD,
        "--dest-dir", str(output_folder),
        "--name-format", file_name,
        *blacklist_options,
    ]


def run_ibom(command: List[str], timeout: float = 300) -> Tuple[bool, str]:
    """Runs iBom; returns (success, console output)."""
    env = dict(os.environ)
    env["INTERACTIVE_HTML_BOM_NO_DISPLAY"] = "1"  # no window nor wx assertion
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    options = {}
    if sys.platform == "win32":
        options["creationflags"] = 0x08000000  # CREATE_NO_WINDOW: no flashing console
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env, **options,
        )
    except subprocess.TimeoutExpired:
        return False, f"iBom did not finish within {timeout:.0f} s."
    except OSError as exc:
        return False, f"Could not start iBom: {exc}"
    output = (result.stdout or "") + (result.stderr or "")
    return result.returncode == 0, output.strip()


def html_file(output_folder: Path, file_name: str) -> Optional[Path]:
    p = Path(output_folder) / f"{file_name}.html"
    return p if p.is_file() else None
