"""Bac2Bac KiCad plugin : plugin KiCad (éditeur de PCB), compagnon de l'application Bac2Bac.

Génère un iBom enrichi avec le bac de chaque composant dans la servante CMS et son code
Farnell. Hors de KiCad (tests, ajout.py), l'import du package n'enregistre rien.
"""

import os

__version__ = "1.0.0"  # reprise par construire_paquet.py (metadata.json du PCM)

try:
    import pcbnew  # noqa: F401  (présent uniquement dans le Python de KiCad)
except ImportError:
    pcbnew = None

# SERVANTE_IBOM_SANS_PLUGIN=1 : Python de KiCad sans interface (essais), où l'enregistrement
# d'un ActionPlugin déclenche une assertion bloquante.
if pcbnew is not None and not os.environ.get("SERVANTE_IBOM_SANS_PLUGIN"):
    from .plugin import ServanteIbomPlugin

    ServanteIbomPlugin().register()
