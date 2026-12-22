"""Cabinet setup shared with the Bac2Bac app: <csv name>.cabinet.json, next to bacs.csv.

The app writes this file (cabinet.js); the plugin only reads it. Without it, the values of
config.ini are used (bacs_par_tiroir, hors_servante).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Tuple, Union


@dataclass(frozen=True)
class Cabinet:
    #: Number of bins of each drawer, in the order of the cabinet.
    capacities: Dict[str, int] = field(default_factory=dict)
    #: Location of the parts kept outside the drawers.
    outside_label: str = "CARTE"
    #: Types (reference prefixes) never kept in the drawers: connectors.
    outside_types: Tuple[str, ...] = ("J",)


def _base(csv_path: Union[str, Path]) -> str:
    """bacs.csv -> bacs"""
    return re.sub(r"\.csv$", "", Path(csv_path).name, flags=re.I)


def cabinet_path(csv_path: Union[str, Path]) -> Path:
    return Path(csv_path).with_name(f"{_base(csv_path)}.cabinet.json")


def journal_path(csv_path: Union[str, Path]) -> Path:
    return Path(csv_path).with_name(f"{_base(csv_path)}.journal.md")


def load_cabinet(csv_path: Union[str, Path]) -> Optional[Cabinet]:
    """Setup of the cabinet of this CSV, or None if there is none. ValueError if it cannot be used."""
    path = cabinet_path(csv_path)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        types = data.get("outsideTypes")
        return Cabinet(
            {str(d["id"]).upper(): int(d["rows"]) * int(d["cols"]) for d in data["drawers"]},
            str(data.get("outsideLabel") or "CARTE").strip().upper(),
            ("J",) if types is None else tuple(str(t).upper() for t in types),
        )
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Could not read {path}: {type(exc).__name__}: {exc}") from exc
