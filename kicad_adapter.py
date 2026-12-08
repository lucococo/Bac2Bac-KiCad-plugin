"""Lecture des empreintes du PCB : seul module qui dépend de l'API Python de KiCad.

KiCad 10 : bindings SWIG (``pcbnew``). Ils disparaissent dans KiCad 11 (API IPC) : seul ce
module sera à réécrire, le reste ne manipule que des ``matching.Composant``.
"""

from __future__ import annotations

from typing import List

from .bom_export import cle_tri_ref
from .matching import Composant


def composants_depuis_board(board) -> List[Composant]:
    """Composants d'un BOARD pcbnew, triés par référence.

    Ignorés : empreintes « board only » (logos, mires…) et références « #… ».
    Marqués non montés : attributs « dnp » et « exclude_from_bom ».
    """
    composants = []
    for fp in board.GetFootprints():
        if fp.IsBoardOnly():
            continue
        ref = fp.GetReference()
        if not ref or ref.startswith("#"):
            continue
        champs = {f.GetName(): f.GetText() for f in fp.GetFields()}
        composants.append(
            Composant(
                ref=ref,
                valeur=fp.GetValue(),
                empreinte=fp.GetFPIDAsString(),
                champs=champs,
                dnp=bool(fp.IsDNP() or fp.IsExcludedFromBOM()),
            )
        )
    return sorted(composants, key=lambda c: cle_tri_ref(c.ref))


def board_courant():
    import pcbnew

    return pcbnew.GetBoard()


def charger_board(chemin: str):
    """Charge un .kicad_pcb sans interface (Python de KiCad), en lecture seule."""
    import pcbnew

    return pcbnew.LoadBoard(str(chemin))
