"""Reads and writes bacs.csv, input safeguards, free bins.

The separator ("," or ";" for Excel in French), the encoding and the line endings are detected
when reading. Writing **only appends to the end of the file**: existing lines, columns added by
hand and comments stay as they are.
"""

from __future__ import annotations

import codecs
import csv
import io
import os
import re
import shutil
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import List, Optional, Union

from .cabinet import Cabinet, load_cabinet
from .matching import (
    OUTSIDE_LABEL,
    RATINGS,
    Entry,
    Index,
    part_key,
    format_rating,
    normalize_package,
    normalize_mpn,
    normalize_type,
    parse_value,
)

COLUMNS = ("bin", "type", "value", "package", "mpn", "farnell")

#: Optional columns: ratings used by the matching (empty = not specified).
#: A bacs.csv without these columns is valid; a new file has them all.
RATING_COLUMNS = RATINGS

#: French names of the columns, in the files made with version 1.0. Both are read, new files are in English.
FRENCH_COLUMNS = {
    "bin": "bac",
    "value": "valeur",
    "package": "boitier",
    "voltage": "tension",
    "technology": "technologie",
    "power": "puissance",
}
_FROM_FRENCH = {french: name for name, french in FRENCH_COLUMNS.items()}

#: Special bin: the part is in the production box of its board.
OUTSIDE_BIN = OUTSIDE_LABEL
#: Its name in the files with French columns.
FRENCH_OUTSIDE_BIN = "CARTE"

#: Number of bins per drawer (replaced by config.ini).
BINS_PER_DRAWER = 42

_CABINET_BIN_RE = re.compile(r"([A-Z]+)(\d+)")  # as in the app: "AA3" is a bin


class StockModified(RuntimeError):
    """bacs.csv was modified (in a spreadsheet?) since it was loaded."""


# --------------------------------------------------------------------------------------
# Bins and values
# --------------------------------------------------------------------------------------


def is_cabinet_bin(bin: str) -> bool:
    '''"A17" -> True; "BOARD", "CUPBOARD", "SHELF 2"… -> False (places outside the cabinet,
    ignored when looking for free bins).'''
    return bool(_CABINET_BIN_RE.fullmatch(bin.strip().upper()))


def split_bin(bin: str) -> Optional[tuple]:
    '''"A17" -> ("A", 17); a place outside the cabinet -> None.'''
    m = _CABINET_BIN_RE.fullmatch(bin.strip().upper())
    return (m.group(1), int(m.group(2))) if m else None


_PREFIXES_R = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, "")]
_PREFIXES_CL = [(1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")]


def format_value(text: str, type_: str) -> str:
    """Standard writing of a value, so that bacs.csv stays consistent.

    R: "4.7k" -> "4k7", "49.9" -> "49R9", "100" -> "100R", "1MEG" -> "1M".
    C, L: "0.1uF" -> "100n", "4.7µF" -> "4u7", "10uH" -> "10u".
    Other types, or unreadable value: text unchanged (without spaces at both ends).
    """
    text = (text or "").strip()
    t = normalize_type(type_)
    v = parse_value(text)
    if t not in ("R", "C", "L") or v is None:
        return text
    if v == 0:
        return "0R" if t == "R" else "0"
    prefixes = _PREFIXES_R if t == "R" else _PREFIXES_CL
    factor, letter = prefixes[-1]
    for f, p in prefixes:
        if v >= f * (1 - 1e-9):
            factor, letter = f, p
            break
    mantissa = f"{v / factor:.4g}"
    if t == "R" and not letter:
        letter = "R"
    if "." in mantissa:
        whole, decimals = mantissa.split(".")
        result = f"{whole}{letter or '.'}{decimals}"
    else:
        result = mantissa + letter
    # Safety: value outside the usual range ("1e-07R"…) -> keep the text as entered.
    check = parse_value(result)
    if check is None or abs(check - v) > abs(v) * 1e-9:
        return text
    return result


# --------------------------------------------------------------------------------------
# Stock
# --------------------------------------------------------------------------------------


@dataclass
class Stock:
    path: Path
    delimiter: str = ","
    encoding: str = "utf-8"
    entries: List[Entry] = field(default_factory=list)
    header: List[str] = field(default_factory=lambda: list(COLUMNS + RATING_COLUMNS))
    french_header: bool = False  # column names of the file: "bac, valeur…" or "bin, value…"
    newline: str = "\n"
    bins_per_drawer: int = BINS_PER_DRAWER
    cabinet: Optional[Cabinet] = None  # settings shared with the app, if any
    _content: Optional[bytes] = field(default=None, repr=False)  # content as read, None if there is no file
    _to_write: List[Entry] = field(default_factory=list, repr=False)

    def index(self, outside_types=()) -> Index:
        return Index(self.entries, self.outside_types(outside_types), self.outside_label)

    # --- Cabinet setup: the one of the app (bacs.cabinet.json), else config.ini ---

    def outside_types(self, default=()) -> tuple:
        return self.cabinet.outside_types if self.cabinet else tuple(default)

    @property
    def outside_label(self) -> str:
        if self.cabinet:
            return self.cabinet.outside_label
        return FRENCH_OUTSIDE_BIN if self.french_header else OUTSIDE_BIN

    def capacity(self, drawer: str) -> int:
        """Number of bins of the drawer."""
        capacities = self.cabinet.capacities if self.cabinet else {}
        return capacities.get(drawer, self.bins_per_drawer)

    def rating_columns(self) -> List[str]:
        """Ratings that have a column in the file (the only ones that can be written)."""
        return [c for c in RATING_COLUMNS if c in self.header]

    def column_name(self, column: str) -> str:
        """Name of a column in this file."""
        return FRENCH_COLUMNS.get(column, column) if self.french_header else column

    # --- Safeguards ----------------------------------------------------------------

    def duplicate(self, mpn: str = "", farnell: str = "") -> Optional[Entry]:
        """Existing line with the same MPN or the same Farnell code."""
        mpn_n = normalize_mpn(mpn)
        far_n = normalize_mpn(farnell)
        for e in self.entries:
            if mpn_n and normalize_mpn(e.mpn) == mpn_n:
                return e
            if far_n and normalize_mpn(e.farnell) == far_n:
                return e
        return None

    def same_part(self, type_: str, value: str, package: str) -> List[Entry]:
        """Existing lines with the same type, value and package."""
        key = part_key(type_, value, package)
        if not key:
            return []
        return [e for e in self.entries if part_key(e.type, e.value, e.package) == key]

    def occupants(self, bin: str) -> List[Entry]:
        bin = bin.strip().upper()
        return [e for e in self.entries if e.bin == bin]

    # --- Free bins -----------------------------------------------------------------

    def drawer_of_type(self, type_: str) -> Optional[str]:
        """Drawer that this type of part uses most, or None."""
        t = normalize_type(type_)
        counts = Counter(
            split_bin(e.bin)[0]
            for e in self.entries
            if split_bin(e.bin) and normalize_type(e.type) == t
        )
        return counts.most_common(1)[0][0] if counts else None

    def used_drawers(self) -> List[str]:
        return sorted({split_bin(e.bin)[0] for e in self.entries if split_bin(e.bin)})

    def free_bins(self, drawer: str) -> List[str]:
        used = {
            split_bin(e.bin)[1]
            for e in self.entries
            if split_bin(e.bin) and split_bin(e.bin)[0] == drawer
        }
        return [f"{drawer}{n}" for n in range(1, self.capacity(drawer) + 1) if n not in used]

    def suggest_bin(self, type_: str, value: str = "") -> Optional[str]:
        """Free bin suggested for a new part.

        In the drawer of its type, the free bin closest to its place in the order of the values
        (just after the closest lower value). No drawer for this type: first bin of the first
        empty drawer. None if the cabinet is full.
        """
        drawer = self.drawer_of_type(type_)
        if drawer is None or not self.free_bins(drawer):
            used = self.used_drawers()
            existing = list(self.cabinet.capacities) if self.cabinet else []
            for letter in existing or "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                if letter not in used:
                    return f"{letter}1"
            for letter in existing or used:
                free = self.free_bins(letter)
                if free:
                    return free[0]
            return None

        free = [split_bin(b)[1] for b in self.free_bins(drawer)]
        target = self._target_position(drawer, type_, value)
        best = min(free, key=lambda n: (abs(n - target), n < target))
        return f"{drawer}{best}"

    def _target_position(self, drawer: str, type_: str, value: str) -> int:
        t = normalize_type(type_)
        v = parse_value(value)
        if v is None:
            return 1
        neighbours = []
        for e in self.entries:
            d = split_bin(e.bin)
            ve = parse_value(e.value)
            if d and d[0] == drawer and normalize_type(e.type) == t and ve is not None:
                neighbours.append((ve, d[1]))
        lower = [(ve, n) for ve, n in neighbours if ve < v]
        if lower:
            return max(lower)[1] + 1  # just after the closest lower value
        higher = [(ve, n) for ve, n in neighbours if ve > v]
        return max(min(higher)[1] - 1, 1) if higher else 1

    # --- Writing -------------------------------------------------------------------

    def new_entry(
        self,
        bin: str,
        type_: str,
        value: str = "",
        package: str = "",
        mpn: str = "",
        farnell: str = "",
        **ratings: str,
    ) -> Entry:
        """Builds a line in the standard writing (type, value, package, bin, and the ratings
        voltage/tolerance/technology/power)."""
        unknown = set(ratings) - set(RATING_COLUMNS)
        if unknown:
            raise TypeError(f"unknown rating(s): {', '.join(sorted(unknown))}")
        return Entry(
            bin=bin.strip().upper(),
            type=normalize_type(type_),
            value=format_value(value, type_),
            package=normalize_package(package),
            mpn=mpn.strip(),
            farnell=farnell.strip(),
            **{name: format_rating(name, v) for name, v in ratings.items()},
        )

    def add(self, entry: Entry) -> Entry:
        """Adds a line (in memory; save() writes it)."""
        entry = replace(entry, line=self._next_line())
        self.entries.append(entry)
        self._to_write.append(entry)
        return entry

    def _next_line(self) -> int:
        return max([e.line for e in self.entries] + [1]) + 1

    def save(self) -> Optional[Path]:
        """Appends the new lines to the file, after a backup in bacs.csv.bak.

        Returns the path of the backup (None if the file did not exist).
        Raises StockModified if the file changed since it was loaded, and PermissionError if it is
        locked (open in Excel).
        """
        if not self._to_write:
            return None
        current = self.path.read_bytes() if self.path.exists() else None
        if current != self._content:
            raise StockModified(
                f"{self.path.name} was modified since it was loaded: reload it."
            )
        missing = [c for c in COLUMNS if c not in self.header]
        missing += [
            c for c in RATING_COLUMNS
            if c not in self.header and any(getattr(e, c) for e in self._to_write)
        ]
        if missing:
            raise ValueError(
                f"{self.path.name}: missing column(s) {', '.join(map(self.column_name, missing))} "
                "(add them to the first line, in a spreadsheet)."
            )

        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=self.delimiter, lineterminator=self.newline)
        if current is None:
            writer.writerow([self.column_name(c) for c in self.header])
        for e in self._to_write:
            values = {c: getattr(e, c) for c in COLUMNS + RATING_COLUMNS}
            writer.writerow([values.get(c, "") for c in self.header])
        addition = buffer.getvalue()

        if current is not None:
            current_text = current.decode(self.encoding)
            if current_text and not current_text.endswith(("\n", "\r")):
                addition = self.newline + addition
        try:
            added_bytes = addition.encode(self._append_encoding(current))
        except UnicodeEncodeError as exc:
            raise ValueError(f"character that {self.encoding} cannot hold: {exc}") from exc
        new_content = (current or b"") + added_bytes

        backup = None
        if current is not None:
            backup = Path(str(self.path) + ".bak")
            shutil.copy2(self.path, backup)
        temporary = Path(str(self.path) + ".tmp")
        temporary.write_bytes(new_content)
        try:
            os.replace(temporary, self.path)
        except OSError:
            temporary.unlink(missing_ok=True)
            raise
        self._content = new_content
        self._to_write.clear()
        return backup

    def _append_encoding(self, current: Optional[bytes]) -> str:
        # Never add a BOM mark in the middle of the file.
        if self.encoding == "utf-8-sig" and current is not None:
            return "utf-8"
        return self.encoding


# --------------------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------------------


def _plain(name: str) -> str:
    '''"Boîtier" -> "boitier", "MPN" -> "mpn".'''
    name = unicodedata.normalize("NFKD", name.strip().lower())
    return "".join(c for c in name if not unicodedata.combining(c))


def _columns(names: List[str]) -> List[str]:
    """Columns of a header, in English: ["bac", "valeur"] -> ["bin", "value"].

    In a file that has a column under both names, the French one counts and the other is left alone.
    """
    return [
        "" if FRENCH_COLUMNS.get(name) in names else _FROM_FRENCH.get(name, name) for name in names
    ]


def detect_delimiter(first_line: str) -> str:
    candidates = [";", ",", "\t"]
    return max(candidates, key=first_line.count) if first_line else ","


def _decode(data: bytes) -> tuple:
    if data.startswith(codecs.BOM_UTF8):
        return data[len(codecs.BOM_UTF8):].decode("utf-8"), "utf-8-sig"
    # Excel often saves in cp1252 ("CSV semicolon delimited") rather than in UTF-8.
    for encoding in ("utf-8", "cp1252"):
        try:
            return data.decode(encoding), encoding
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1"), "latin-1"


def load_stock(path: Union[str, Path], bins_per_drawer: int = BINS_PER_DRAWER) -> Stock:
    """Loads bacs.csv. No file gives an empty stock (the file is created by save())."""
    path = Path(path)
    cabinet = load_cabinet(path)
    if not path.exists():
        return Stock(path, bins_per_drawer=bins_per_drawer, cabinet=cabinet)

    content = path.read_bytes()
    text, encoding = _decode(content)
    first_line = text.splitlines()[0] if text else ""
    delimiter = detect_delimiter(first_line)
    newline = "\r\n" if "\r\n" in text else "\n"
    stock = Stock(
        path,
        delimiter,
        encoding,
        newline=newline,
        bins_per_drawer=bins_per_drawer,
        cabinet=cabinet,
        _content=content,
    )

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    try:
        names = [_plain(c) for c in next(reader)]
    except StopIteration:
        stock.header = list(COLUMNS + RATING_COLUMNS)
        return stock
    stock.header = _columns(names)
    stock.french_header = "bac" in names
    if "bin" not in stock.header:
        raise ValueError(f'{path}: no "bac" or "bin" column (first line: {first_line})')

    for number, line in enumerate(reader, start=2):
        values = dict(zip(stock.header, (c.strip() for c in line)))
        if not any(values.values()):
            continue  # empty line
        bin = values.get("bin", "")
        if not bin or bin.startswith("#"):
            continue  # line without a bin, or comment
        stock.entries.append(
            Entry(
                bin=bin.upper(),
                type=values.get("type", ""),
                value=values.get("value", ""),
                package=values.get("package", ""),
                mpn=values.get("mpn", ""),
                farnell=values.get("farnell", ""),
                line=number,
                **{c: values.get(c, "") for c in RATING_COLUMNS},
            )
        )
    return stock
