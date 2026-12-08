"""Appel d'InteractiveHtmlBom (iBom) en processus externe, par sa ligne de commande.

iBom est le plugin du PCM (dossier 3rdparty de KiCad) ; il se lance avec le Python de KiCad.
Les réglages de l'utilisateur (ibom.config.ini du projet, sinon config.ini d'iBom) sont repris
avec --use-ini ; seules les options utiles au plugin sont imposées.
"""

from __future__ import annotations

import configparser
import os
import subprocess
import sys
from pathlib import Path
from typing import Iterable, List, Optional, Tuple

from .bom_export import CHAMP_DNP_IBOM, CHAMPS_IBOM

DOSSIER_IBOM_PCM = "org_openscopeproject_InteractiveHtmlBom"
SCRIPT_IBOM = "generate_interactive_bom.py"


class IbomErreur(RuntimeError):
    pass


def dossiers_documents() -> List[Path]:
    """Dossier Documents de Windows (souvent redirigé vers OneDrive), puis ~/Documents."""
    dossiers = []
    if os.name == "nt":
        try:
            import ctypes

            tampon = ctypes.create_unicode_buffer(260)
            if ctypes.windll.shell32.SHGetFolderPathW(None, 5, None, 0, tampon) == 0:  # CSIDL_PERSONAL
                dossiers.append(Path(tampon.value))
        except (AttributeError, OSError):
            pass
    dossiers.append(Path.home() / "Documents")
    return list(dict.fromkeys(dossiers))


def trouver_ibom(chemin_config: str = "") -> Path:
    """Chemin de generate_interactive_bom.py : config.ini, sinon dossier 3rdparty de KiCad."""
    candidats = []
    if chemin_config:
        p = Path(chemin_config)
        candidats.append(p / SCRIPT_IBOM if p.is_dir() else p)
    for variable in ("KICAD10_3RD_PARTY", "KICAD9_3RD_PARTY"):
        if os.environ.get(variable):
            candidats.append(Path(os.environ[variable]) / "plugins" / DOSSIER_IBOM_PCM / SCRIPT_IBOM)
    for documents in dossiers_documents():
        for version in ("10.0", "9.0"):
            candidats.append(
                documents / "KiCad" / version / "3rdparty" / "plugins" / DOSSIER_IBOM_PCM / SCRIPT_IBOM
            )
    for c in candidats:
        if c.is_file():
            return c
    raise IbomErreur(
        "iBom introuvable. Installez « Interactive Html Bom » avec le gestionnaire de plugins "
        "(PCM) de KiCad, ou indiquez le chemin de generate_interactive_bom.py dans config.ini "
        "(section [ibom], clé chemin)."
    )


def trouver_python(chemin_config: str = "") -> Path:
    """Python de KiCad (celui qui a pcbnew). Dans KiCad, sys.executable est kicad.exe ou
    pcbnew.exe : python.exe est dans le même dossier bin."""
    candidats = []
    if chemin_config:
        candidats.append(Path(chemin_config))
    executable = Path(sys.executable)
    if executable.name.lower().startswith("python"):
        candidats.append(executable)
    candidats.append(executable.parent / "python.exe")
    candidats.append(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "KiCad" / "10.0" / "bin" / "python.exe")
    candidats.append(Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "KiCad" / "10.0" / "bin" / "python.exe")
    for c in candidats:
        if c.is_file():
            return c
    raise IbomErreur(
        "Python de KiCad introuvable : indiquez-le dans config.ini (section [ibom], clé python)."
    )


def blacklist_ini(pcb: Path, script: Path) -> List[str]:
    """Liste noire de l'utilisateur, lue dans l'ini qu'iBom utilise avec --use-ini :
    ibom.config.ini du projet, sinon config.ini d'iBom."""
    for ini in (Path(pcb).parent / "ibom.config.ini", Path(script).parent / "config.ini"):
        if ini.is_file():
            cp = configparser.ConfigParser(interpolation=None, strict=False)
            try:
                cp.read(ini, encoding="utf-8")
            except (configparser.Error, UnicodeDecodeError):
                return []
            texte = cp.get("general", "component_blacklist", fallback="")
            return [b.strip() for b in texte.split(",") if b.strip()]
    return []


def commande_ibom(
    python: Path,
    script: Path,
    pcb: Path,
    extra_data: Path,
    dossier_sortie: Path,
    nom_fichier: str,
    prefixes_exclus: Iterable[str] = (),
) -> List[str]:
    """Ligne de commande iBom (sans ouvrir de navigateur : le plugin s'en charge).

    `prefixes_exclus` (« TP »…) s'ajoutent à la liste noire de l'utilisateur : --blacklist
    remplace celle de l'ini, on y recopie donc la sienne.
    """
    champs_affiches = ["Value", "Footprint"] + CHAMPS_IBOM
    champs_groupes = ["Value", "Footprint", "Bac", "Farnell"]
    blacklist = []
    if prefixes_exclus:
        blacklist = blacklist_ini(pcb, script)
        blacklist += [f"{p}*" for p in prefixes_exclus if f"{p}*" not in blacklist]
    options_blacklist = ["--blacklist", ",".join(blacklist)] if blacklist else []
    return [
        str(python), str(script), str(pcb),
        "--use-ini",
        "--no-browser",
        "--extra-data-file", str(extra_data),
        "--show-fields", ",".join(champs_affiches),
        "--group-fields", ",".join(champs_groupes),
        "--dnp-field", CHAMP_DNP_IBOM,
        "--dest-dir", str(dossier_sortie),
        "--name-format", nom_fichier,
        *options_blacklist,
    ]


def lancer_ibom(commande: List[str], timeout: float = 300) -> Tuple[bool, str]:
    """Lance iBom ; renvoie (succès, sortie console)."""
    env = dict(os.environ)
    env["INTERACTIVE_HTML_BOM_NO_DISPLAY"] = "1"  # aucune fenêtre ni assertion wx
    env.pop("PYTHONHOME", None)
    env.pop("PYTHONPATH", None)
    options = {}
    if sys.platform == "win32":
        options["creationflags"] = 0x08000000  # CREATE_NO_WINDOW : pas de console qui clignote
    try:
        resultat = subprocess.run(
            commande, capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=env, **options,
        )
    except subprocess.TimeoutExpired:
        return False, f"iBom n'a pas terminé en {timeout:.0f} s."
    except OSError as exc:
        return False, f"Impossible de lancer iBom : {exc}"
    sortie = (resultat.stdout or "") + (resultat.stderr or "")
    return resultat.returncode == 0, sortie.strip()


def fichier_html(dossier_sortie: Path, nom_fichier: str) -> Optional[Path]:
    p = Path(dossier_sortie) / f"{nom_fichier}.html"
    return p if p.is_file() else None
