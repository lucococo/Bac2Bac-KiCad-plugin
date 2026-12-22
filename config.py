"""Lecture et écriture de config.ini.

Les données de l'utilisateur (config.ini, cache Farnell, et bacs.csv si son chemin est relatif)
sont dans un dossier utilisateur, %APPDATA%/bac2bac_kicad, et non dans le dossier du plugin :
le gestionnaire de plugins de KiCad (PCM) efface ce dernier à chaque mise à jour.
Un config.ini déjà présent dans le dossier du plugin (installation par jonction) reste lu.
"""

from __future__ import annotations

import configparser
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple, Union

DOSSIER_PLUGIN = Path(__file__).resolve().parent


def dossier_utilisateur() -> Path:
    """Dossier des données de l'utilisateur (BAC2BAC_KICAD_DIR pour le remplacer)."""
    if os.environ.get("BAC2BAC_KICAD_DIR"):
        return Path(os.environ["BAC2BAC_KICAD_DIR"])
    if os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "bac2bac_kicad"
    return Path.home() / ".config" / "bac2bac_kicad"


def ancien_dossier_utilisateur() -> Path:
    """Dossier des versions 1.0 du plugin, encore utilisé tant que l'utilisateur en a un."""
    return dossier_utilisateur().with_name("servante_ibom")


def fichier_config() -> Path:
    """config.ini en usage : celui du dossier utilisateur, sinon celui de l'ancien dossier utilisateur
    (servante_ibom) ou du dossier du plugin, sinon celui (à créer) du dossier utilisateur."""
    utilisateur = dossier_utilisateur() / "config.ini"
    anciens = (ancien_dossier_utilisateur() / "config.ini", DOSSIER_PLUGIN / "config.ini")
    if not utilisateur.exists():
        for ancien in anciens:
            if ancien.exists():
                return ancien
    return utilisateur


def chemin_cache_farnell() -> Path:
    """Cache des réponses de l'API, à côté du config.ini en usage."""
    return fichier_config().parent / "farnell_cache.json"


@dataclass
class Config:
    chemin_inventaire: Path
    bacs_par_tiroir: int = 42
    nombre_cartes: int = 1
    cle_api_farnell: str = ""
    magasin_farnell: str = "fr.farnell.com"
    dossier_sortie: str = "bom"  # relatif au dossier du PCB
    chemin_ibom: str = ""  # vide = détection automatique (iBom du PCM)
    python_kicad: str = ""  # vide = détection automatique
    #: Préfixes de référence ignorés partout (analyse, BOM Farnell, iBom) : points de test.
    prefixes_exclus: Tuple[str, ...] = ("TP",)
    #: Préfixes jamais rangés dans la servante (bac CARTE d'office), mais gardés dans l'iBom
    #: et la BOM Farnell : connecteurs.
    prefixes_hors_servante: Tuple[str, ...] = ("J",)


def _prefixes(texte: str) -> Tuple[str, ...]:
    """« TP, MH » -> (« TP », « MH ») ; « TP* » accepté (forme de la liste noire d'iBom)."""
    return tuple(dict.fromkeys(p.rstrip("*").upper() for p in re.split(r"[\s,;]+", texte) if p.rstrip("*")))


def charger_config(fichier: Optional[Union[str, Path]] = None) -> Config:
    if fichier is None:
        fichier = fichier_config()
    fichier = Path(fichier)
    base = fichier.parent  # chemins relatifs : par rapport au dossier du config.ini
    if not fichier.exists():
        # Pas encore de config.ini : valeurs de l'exemple, chemins relatifs au dossier prévu.
        fichier = _exemple(fichier)
    cp = configparser.ConfigParser()
    cp.read(fichier, encoding="utf-8")

    chemin = Path(os.path.expandvars(cp.get("inventaire", "chemin", raw=True, fallback="bacs.csv")))
    if not chemin.is_absolute():
        chemin = base / chemin
    return Config(
        chemin_inventaire=chemin,
        bacs_par_tiroir=cp.getint("inventaire", "bacs_par_tiroir", fallback=42),
        nombre_cartes=cp.getint("bom", "nombre_cartes", fallback=1),
        cle_api_farnell=cp.get("farnell", "cle_api", fallback="").strip(),
        magasin_farnell=cp.get("farnell", "magasin", fallback="fr.farnell.com").strip(),
        dossier_sortie=cp.get("bom", "dossier_sortie", fallback="bom").strip() or "bom",
        chemin_ibom=cp.get("ibom", "chemin", fallback="").strip(),
        python_kicad=cp.get("ibom", "python", fallback="").strip(),
        prefixes_exclus=_prefixes(cp.get("composants", "exclus", fallback="TP")),
        prefixes_hors_servante=_prefixes(cp.get("composants", "hors_servante", fallback="J")),
    )


def _exemple(fichier: Path) -> Path:
    """config.example.ini à côté de `fichier`, sinon celui du plugin."""
    voisin = fichier.parent / "config.example.ini"
    return voisin if voisin.exists() else DOSSIER_PLUGIN / "config.example.ini"


def enregistrer_chemin_inventaire(
    chemin: Union[str, Path], fichier: Optional[Union[str, Path]] = None
) -> Path:
    """Écrit `chemin` dans la clé chemin de la section [inventaire] de config.ini.

    Modification ligne à ligne : commentaires, autres réglages, encodage et fins de ligne
    conservés. Si config.ini n'existe pas, il est créé (dossier compris) à partir de
    config.example.ini.
    Le chemin est enregistré relatif au dossier du fichier s'il s'y trouve, absolu sinon.
    Renvoie le fichier écrit.
    """
    fichier = Path(fichier) if fichier is not None else fichier_config()
    source = fichier if fichier.exists() else _exemple(fichier)
    texte = source.read_bytes().decode("utf-8-sig") if source.exists() else ""
    fin_ligne = "\r\n" if "\r\n" in texte else "\n"

    chemin = Path(chemin).resolve()
    try:
        valeur = chemin.relative_to(fichier.parent.resolve()).as_posix()
    except ValueError:
        valeur = str(chemin)
    nouvelle = f"chemin = {valeur}"

    lignes = texte.splitlines()
    section, debut_section, fait = None, None, False
    for i, ligne in enumerate(lignes):
        brute = ligne.strip()
        if brute.startswith("[") and brute.endswith("]"):
            if section == "inventaire" and not fait:
                break  # fin de [inventaire] sans clé chemin
            section = brute[1:-1].strip().lower()
            if section == "inventaire":
                debut_section = i
            continue
        if section == "inventaire" and not brute.startswith((";", "#")):
            cle = brute.split("=", 1)[0].split(":", 1)[0].strip().lower()
            if cle == "chemin" and ("=" in brute or ":" in brute):
                lignes[i] = nouvelle
                fait = True
                break
    if not fait:
        if debut_section is None:
            if lignes and lignes[-1].strip():
                lignes.append("")
            lignes += ["[inventaire]", nouvelle]
        else:
            lignes.insert(debut_section + 1, nouvelle)

    fichier.parent.mkdir(parents=True, exist_ok=True)
    with open(fichier, "w", encoding="utf-8", newline="") as f:
        f.write(fin_ligne.join(lignes) + fin_ligne)
    return fichier
