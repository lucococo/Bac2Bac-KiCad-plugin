"""Reads the footprints of the PCB: the only module that uses KiCad's Python API.

KiCad 10: SWIG bindings (``pcbnew``). KiCad 11 removes them (IPC API): only this module will have
to be rewritten, the rest only handles ``matching.Part``.
"""

from __future__ import annotations

from typing import List

from .bom_export import ref_sort_key
from .matching import Part


def parts_from_board(board) -> List[Part]:
    """Parts of a pcbnew BOARD, sorted by reference.

    Ignored: "board only" footprints (logos, fiducials…) and "#…" references.
    Marked as not placed: "dnp" and "exclude_from_bom" attributes.
    """
    parts = []
    for fp in board.GetFootprints():
        if fp.IsBoardOnly():
            continue
        ref = fp.GetReference()
        if not ref or ref.startswith("#"):
            continue
        fields = {f.GetName(): f.GetText() for f in fp.GetFields()}
        parts.append(
            Part(
                ref=ref,
                value=fp.GetValue(),
                footprint=fp.GetFPIDAsString(),
                fields=fields,
                dnp=bool(fp.IsDNP() or fp.IsExcludedFromBOM()),
            )
        )
    return sorted(parts, key=lambda c: ref_sort_key(c.ref))


def current_board():
    import pcbnew

    return pcbnew.GetBoard()


def load_board(path: str):
    """Loads a .kicad_pcb without a user interface (KiCad's Python), read-only."""
    import pcbnew

    return pcbnew.LoadBoard(str(path))
