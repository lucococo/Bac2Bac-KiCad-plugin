"""Analyse d'un PCB et génération des sorties (sans interface : utilisable et testable hors wx).

1. analyser() : matching de chaque composant dans bacs.csv, regroupement en lignes de BOM ;
2. generer() : codes Farnell manquants (API), <projet>_bom_farnell.csv, données pour iBom,
   puis <projet>_ibom.html par iBom.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .bom_export import (
    LigneBom,
    completer_farnell,
    ecrire_bom_farnell,
    ecrire_extra_data,
    grouper,
    lignes_a_referencer,
    verifier_farnell,
)
from .config import Config
from .inventaire import charger
from .matching import Composant, normaliser_type


@dataclass
class Analyse:
    composants: List[Composant]
    lignes: List[LigneBom]
    exclus: List[Composant] = field(default_factory=list)  # points de test… (config.ini)
    hors_servante: tuple = ()  # types jamais rangés dans les tiroirs

    @property
    def champs_par_ref(self) -> Dict[str, Dict[str, str]]:
        return {c.ref: c.champs for c in self.composants}


def analyser(composants: List[Composant], config: Config) -> Analyse:
    """Matching des composants ; ceux des préfixes exclus (TP…) sont mis de côté."""
    exclus_types = {normaliser_type(p) for p in config.prefixes_exclus}
    gardes = [c for c in composants if c.type not in exclus_types]
    exclus = [c for c in composants if c.type in exclus_types]
    inventaire = charger(config.chemin_inventaire, config.bacs_par_tiroir)
    index = inventaire.index(config.prefixes_hors_servante)
    return Analyse(gardes, grouper(index.chercher_tous(gardes)), exclus,
                   inventaire.types_hors_servante(config.prefixes_hors_servante))


@dataclass
class Rapport:
    bom_csv: Optional[Path] = None
    extra_data: Optional[Path] = None
    html: Optional[Path] = None
    ibom_ok: bool = False
    sortie_ibom: str = ""
    messages: List[str] = field(default_factory=list)
    a_referencer: List[LigneBom] = field(default_factory=list)


def noms_sorties(pcb: Path, config: Config) -> Dict[str, Path]:
    dossier = Path(config.dossier_sortie)
    if not dossier.is_absolute():
        dossier = pcb.parent / dossier
    nom = pcb.stem
    return {
        "dossier": dossier,
        "ibom": dossier / f"{nom}_ibom.html",
        "bom_csv": dossier / f"{nom}_bom_farnell.csv",
        "extra_data": dossier / f"{nom}_servante.xml",
    }


def generer(
    pcb: Path,
    analyse: Analyse,
    config: Config,
    nombre_cartes: int = 1,
    utiliser_api: bool = True,
    avec_ibom: bool = True,
    progression: Callable[[str], None] = lambda message: None,
) -> Rapport:
    """Génère les sorties dans le dossier de sortie ; ne touche ni au PCB ni au schéma."""
    from .farnell_api import client_depuis_config
    from .lancer_ibom import IbomErreur, commande_ibom, lancer_ibom, trouver_ibom, trouver_python

    pcb = Path(pcb)
    rapport = Rapport()
    sorties = noms_sorties(pcb, config)
    sorties["dossier"].mkdir(parents=True, exist_ok=True)

    if utiliser_api:
        client = client_depuis_config(config)
        if client.disponible:
            progression("Vérification des codes Farnell existants…")
            rapport.messages += verifier_farnell(analyse.lignes, client.verifier_code)
            progression("Recherche des codes Farnell manquants…")

            rapport.messages += completer_farnell(analyse.lignes, client.code_pour_mpn)
        else:
            rapport.messages.append("API Farnell non configurée : codes manquants non cherchés.")
    rapport.a_referencer = lignes_a_referencer(analyse.lignes)

    progression("Écriture de la BOM Farnell…")
    n = ecrire_bom_farnell(sorties["bom_csv"], analyse.lignes, nombre_cartes)
    rapport.bom_csv = sorties["bom_csv"]
    rapport.messages.append(f"BOM Farnell : {n} lignes, quantités pour {nombre_cartes} carte(s).")

    ecrire_extra_data(sorties["extra_data"], analyse.lignes, analyse.champs_par_ref)
    rapport.extra_data = sorties["extra_data"]

    if avec_ibom:
        progression("Génération de l'iBom…")
        try:
            commande = commande_ibom(
                trouver_python(config.python_kicad),
                trouver_ibom(config.chemin_ibom),
                pcb,
                sorties["extra_data"],
                sorties["dossier"],
                sorties["ibom"].stem,
                config.prefixes_exclus,
            )
        except IbomErreur as exc:
            rapport.messages.append(str(exc))
            return rapport
        rapport.ibom_ok, rapport.sortie_ibom = lancer_ibom(commande)
        if rapport.ibom_ok and sorties["ibom"].is_file():
            rapport.html = sorties["ibom"]
        else:
            rapport.ibom_ok = False
            rapport.messages.append("iBom a échoué (voir le détail).")
    return rapport
