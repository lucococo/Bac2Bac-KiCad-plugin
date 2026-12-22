"""Adds new lines to bacs.csv, for example when an order arrives.

Usage:
    python add_parts.py                 # the bacs.csv set in config.ini
    python add_parts.py --csv other.csv

For each part: type the Farnell code or the MPN, then the type, the value, the package and, for
passives, the ratings (voltage, tolerance, technology, power, if bacs.csv has these columns).
The script suggests a free bin (Enter to accept) and adds the line.
Safeguards: an MPN or a Farnell code already in stock gives its bin, a used bin or an identical
part asks for a confirmation, and bacs.csv.bak is made before each write.
"""

from __future__ import annotations

if __name__ == "__main__" and not __package__:
    # Run as a script ("python add_parts.py"): attach it to the package for the relative imports
    # (the folder must be named bac2bac_kicad, as in KiCad).
    import sys as _sys
    from pathlib import Path as _Path

    _here = _Path(__file__).resolve().parent
    _sys.path.insert(0, str(_here.parent))
    __package__ = _here.name

import argparse
import sys
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional

from .stock import (
    Stock,
    StockModified,
    load_stock,
    split_bin,
    is_cabinet_bin,
    format_value,
)
from .farnell_api import FarnellError, client_from_config, is_farnell_code, lookup_for_adding
from .journal import log_additions
from .matching import (
    Entry,
    PASSIVE_TYPES,
    format_rating,
    normalize_package,
    normalize_type,
    parse_power,
    parse_voltage,
    parse_tolerance,
    parse_value,
)

#: Ratings asked for each type (the other types have none).
RATINGS_BY_TYPE = {
    "R": ("tolerance", "power", "technology"),
    "C": ("voltage", "tolerance", "technology"),
    "CP": ("voltage", "tolerance", "technology"),
    "L": ("tolerance",),
}

_RATING_QUESTIONS = {
    "voltage": ("Voltage (e.g. 50V)", parse_voltage),
    "tolerance": ("Tolerance (e.g. 1%)", parse_tolerance),
    "technology": ("Technology (e.g. X7R, C0G, thin film)", None),
    "power": ("Power (e.g. 0.25W, 1/4W)", parse_power),
}

#: Looks up a part (see farnell_api.lookup_for_adding). Returns a dict that can hold mpn, farnell,
#: manufacturer, description, type, value, package, a list of such dicts to choose from, or None.
Lookup = Callable[[str], Optional[Dict[str, str]]]


def describe(e: Entry) -> str:
    pieces = [
        e.type, e.value, e.package, e.ratings.text(),
        e.mpn and f"MPN {e.mpn}", e.farnell and f"Farnell {e.farnell}",
    ]
    return " ".join(m for m in pieces if m)


class PartEntry:
    def __init__(
        self,
        path: Path,
        bins_per_drawer: int = 42,
        read: Callable[[str], str] = input,
        write: Callable[[str], None] = print,
        lookup: Optional[Lookup] = None,
        outside_types: Iterable[str] = ("J",),
    ):
        self.path = Path(path)
        self.outside_types = {normalize_type(t) for t in outside_types}
        self.bins_per_drawer = bins_per_drawer
        self.read = read
        self.write = write
        self.lookup = lookup
        self.added_count = 0
        self._columns_reported = False

    # --- Dialog --------------------------------------------------------------------

    def ask(self, question: str, default: str = "") -> str:
        """Enter = default value, "-" = empty the field."""
        prompt = f"{question} [{default}]: " if default else f"{question}: "
        answer = self.read(prompt).strip()
        if answer == "-":
            return ""
        return answer or default

    def confirm(self, question: str, default: bool = False) -> bool:
        answer = self.read(f"{question} [{'Y/n' if default else 'y/N'}]: ").strip().lower()
        return default if not answer else answer.startswith("y")

    # --- Loop ----------------------------------------------------------------------

    def run(self) -> int:
        self.write(f"Stock file: {self.path}")
        while True:
            try:
                typed = self.ask("\nFarnell code or MPN (Enter to quit)")
                if not typed:
                    break
                self.handle(typed)
            except (EOFError, KeyboardInterrupt):
                self.write("\nInterrupted.")
                break
        self.write(f"{self.added_count} line(s) added.")
        return self.added_count

    def handle(self, typed: str) -> Optional[Entry]:
        """Handles one part; returns the added line, or None (duplicate, cancelled, error)."""
        stock = load_stock(self.path, self.bins_per_drawer)  # read again each time: edited elsewhere?

        if is_farnell_code(typed):
            mpn, farnell = "", typed
            self.write(f"  -> Farnell code {farnell}")
        else:
            mpn, farnell = typed, ""
            self.write(f"  -> MPN {mpn}")

        if self._already_in_stock(stock, mpn, farnell):  # before the API: no useless call
            return None
        info = self._query_api(typed)
        mpn_api = "" if mpn else info.get("mpn", "")
        farnell_api = "" if farnell else info.get("farnell", "")
        if self._already_in_stock(stock, mpn or mpn_api, farnell or farnell_api):
            return None

        type_ = self._ask_type(info.get("type", ""))
        value = self._ask_value(type_, info.get("value", ""))
        package = self._ask_package(info.get("package", ""))
        ratings = self._ask_ratings(stock, type_, info)
        if not mpn:
            mpn = self.ask("MPN" if mpn_api else "MPN (optional)", mpn_api)
        if not farnell:
            farnell = self.ask(
                "Farnell code" if farnell_api else "Farnell code (optional)", farnell_api
            )
        if self._already_in_stock(stock, mpn, farnell):
            return None

        identical = stock.same_part(type_, value, package)
        if identical:
            self.write("  Identical part (type, value, package) already in stock:")
            for e in identical:
                self.write(f"    {e.bin}: {describe(e)}")
            if not self.confirm("Add a new line anyway?"):
                return None

        bin = self._choose_bin(stock, type_, value)
        if not bin:
            self.write("  Cancelled.")
            return None

        line = stock.add(stock.new_entry(bin, type_, value, package, mpn, farnell, **ratings))
        try:
            stock.save()
        except PermissionError:
            self.write(
                f"  Could not write {self.path.name}: is it open in Excel? "
                "Close it, then enter this part again."
            )
            return None
        except (StockModified, ValueError) as exc:
            self.write(f"  {exc} Line not added, enter this part again.")
            return None
        self.added_count += 1
        try:
            log_additions(self.path, [line])
        except OSError as exc:
            self.write(f"  Line added, but the journal could not be written: {exc}")
        self.write(f"  Added: {line.bin} | {describe(line)}")
        return line

    # --- Steps ---------------------------------------------------------------------

    def _query_api(self, typed: str) -> Dict[str, str]:
        """Farnell data used as default answers ({} without the API or when nothing is found)."""
        if not self.lookup:
            return {}
        try:
            result = self.lookup(typed)
        except FarnellError as exc:
            self.write(f"  Farnell API unavailable ({exc}): enter the part by hand.")
            return {}
        if not result:
            self.write("  Not found at Farnell: enter the part by hand.")
            return {}
        if isinstance(result, list):
            self.write("  No identical MPN at Farnell. Close ones:")
            for i, candidate in enumerate(result, 1):
                self.write(f"    {i}. {candidate.get('summary', candidate.get('mpn', ''))}")
            choice = self.ask("Number of the right part (Enter = none)")
            if not (choice.isdigit() and 1 <= int(choice) <= len(result)):
                return {}
            info = result[int(choice) - 1]
        else:
            info = result
        if info.get("summary"):
            self.write(f"  Farnell {info['summary']}")
        if info.get("description"):
            self.write(f"  {info['description']}")
        return info

    def _already_in_stock(self, stock: Stock, mpn: str, farnell: str) -> bool:
        existing = stock.duplicate(mpn, farnell)
        if existing:
            self.write(
                f"  Already in stock: bin {existing.bin} ({describe(existing)}, "
                f"line {existing.line}). Nothing added."
            )
            return True
        return False

    def _ask_type(self, default: str) -> str:
        while True:
            t = normalize_type(self.ask("Type (R, C, L, D, U, Q, Y…)", default))
            if t:
                return t
            self.write("  The type is required (reference prefix: R, C, U…).")

    def _ask_value(self, type_: str, default: str) -> str:
        passive = type_ in PASSIVE_TYPES
        while True:
            v = self.ask("Value" if passive else "Value (optional)", default)
            if passive and v and parse_value(v) is None:
                self.write(f"  \"{v}\" is not a readable value (e.g. 4k7, 100n, 2R2).")
                if not self.confirm("Keep it as it is?"):
                    continue
            standard = format_value(v, type_)
            if standard != v:
                self.write(f"  -> {standard}")
            return standard

    def _ask_package(self, default: str) -> str:
        b = self.ask("Package (e.g. 0805, SOT-23, or a KiCad footprint name)", default)
        n = normalize_package(b)
        if n != b:
            self.write(f"  -> {n}")
        return n

    def _ask_ratings(self, stock: Stock, type_: str, info: Dict[str, str]) -> Dict[str, str]:
        """Voltage, tolerance, technology, power (depending on the type, optional), pre-filled by
        the API. Only the columns that bacs.csv has: adding a part does not change the header."""
        wanted = RATINGS_BY_TYPE.get(type_, ())
        present = stock.rating_columns()
        missing = [c for c in wanted if c not in present]
        if missing and not self._columns_reported:
            self.write(
                f"  ({self.path.name} has no column {', '.join(map(stock.column_name, missing))}: add it "
                "to the first line in a spreadsheet to fill it in.)"
            )
            self._columns_reported = True
        ratings = {}
        for name in wanted:
            if name not in present:
                continue
            question, analysis = _RATING_QUESTIONS[name]
            while True:
                text = self.ask(f"{question} (optional)", info.get(name, ""))
                if text and analysis and analysis(text) is None:
                    self.write(f"  \"{text}\" is not readable.")
                    if not self.confirm("Keep it as it is?"):
                        continue
                break
            standard = format_rating(name, text)
            if standard != text:
                self.write(f"  -> {standard}")
            ratings[name] = standard
        return ratings

    def _choose_bin(self, stock: Stock, type_: str, value: str) -> str:
        outside = {normalize_type(t) for t in stock.outside_types(self.outside_types)}
        if type_ in outside:  # connectors: never in the cabinet
            suggestion = stock.outside_label
        else:
            suggestion = stock.suggest_bin(type_, value) or ""
        if not suggestion:
            self.write("  The cabinet is full: enter a location.")
        while True:
            bin = self.ask("Bin", suggestion).upper()
            if not bin:
                return ""
            d = split_bin(bin)
            if d and d[1] > stock.capacity(d[0]):
                self.write(f"  Drawer {d[0]} only has {stock.capacity(d[0])} bins.")
                if not self.confirm("Use this bin anyway?"):
                    continue
            occupants = stock.occupants(bin)
            if occupants and is_cabinet_bin(bin):  # outside the cabinet (BOARD…): sharing is normal
                self.write(f"  Bin {bin} is already used:")
                for e in occupants:
                    self.write(f"    {describe(e)}")
                if not self.confirm("Share this bin?"):
                    continue
            return bin


def main(argv=None) -> int:
    from .config import load_config

    config = load_config()
    parser = argparse.ArgumentParser(description="Add parts to bacs.csv")
    parser.add_argument("--csv", type=Path, default=config.stock_path, help="stock file")
    parser.add_argument("--no-api", action="store_true", help="do not query Farnell")
    args = parser.parse_args(argv)

    lookup = None
    if not args.no_api:
        client = client_from_config(config)
        if client.available:
            lookup = lookup_for_adding(client)
        else:
            print("Farnell API not set up (api_key in config.ini): enter the parts by hand.")
    print("Enter = the value between [ ], \"-\" = leave empty.")
    PartEntry(
        args.csv, config.bins_per_drawer, lookup=lookup,
        outside_types=config.outside_prefixes,
    ).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
