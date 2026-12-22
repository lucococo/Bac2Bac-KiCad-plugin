"""Journal of changes shared with the Bac2Bac app: <csv name>.journal.md, next to bacs.csv.

Same format as the app (appendJournal in main.js), whose Journal window shows these lines.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional, Union

from .cabinet import journal_path
from .matching import Entree

_EXTRA = ("mpn", "farnell", "tension", "tolerance", "technologie", "puissance")


def describe_addition(e: Entree) -> str:
    """R 10k 0805 → A12 (mpn RC0805FR-0710KL, farnell 9237755)"""
    label = " ".join(x for x in (e.type, e.valeur or e.mpn, e.boitier) if x)
    extra = ", ".join(f"{name} {getattr(e, name)}" for name in _EXTRA if getattr(e, name))
    return f"{label} → {e.bac}" + (f" ({extra})" if extra else "")


def log_additions(
    csv_path: Union[str, Path], entries: Iterable[Entree], now: Optional[datetime] = None
) -> None:
    """Adds one entry to the journal, which is created if needed. OSError if it cannot be written."""
    lines = [" ".join(f"- [add] {describe_addition(e)}".split()) for e in entries]
    if not lines:
        return
    path, name = journal_path(csv_path), Path(csv_path).name
    text = ""
    if not path.exists():
        text = (
            f"# Bac2Bac journal — {name}\n\n"
            "Every change saved by Bac2Bac is added at the end of this file (Window › Journal of changes shows it).\n"
            "Line format: `- [kind] description`, kind = move, swap, add, edit, delete or drawer.\n"
        )
    count = f"{len(lines)} change{'s' if len(lines) > 1 else ''}"
    text += f"\n## {now or datetime.now():%Y-%m-%d %H:%M:%S} — Added to {name} with ajout.py ({count})\n\n"
    text += "\n".join(lines) + "\n"
    with open(path, "a", encoding="utf-8", newline="") as f:
        f.write(text)
