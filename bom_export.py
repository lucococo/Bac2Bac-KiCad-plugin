"""Groups the results into BOM lines, and writes the Farnell BOM and the extra data of iBom.

Pure Python, can be tested without KiCad.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List

from .stock import split_bin
from .matching import PASSIVE_TYPES, Ratings, Result, value_key, parse_value

#: Word added to the Farnell search of a passive without an MPN ("résistance 33R 0805").
#: In French, because the search runs on fr.farnell.com.
_SEARCH_WORDS = {"R": "résistance", "C": "condensateur", "L": "inductance", "FB": "ferrite"}


def ref_sort_key(ref: str):
    """Natural sort: C2 before C10."""
    return [int(m) if m.isdigit() else m for m in re.split(r"(\d+)", ref)]


@dataclass
class BomLine:
    """Identical parts (same bin, same value, same package, same MPN/Farnell code)."""

    refs: List[str]
    type: str
    value: str
    package: str
    footprint: str
    mpn: str
    bin: str
    farnell: str
    farnell_source: str  # "symbol", "stock", "api" or ""
    method: str  # see Result.method
    warnings: Dict[str, List[str]] = field(default_factory=dict)  # message -> references
    ratings: Ratings = field(default_factory=Ratings)  # required voltage, tolerance…

    @property
    def quantity(self) -> int:
        return len(self.refs)

    @property
    def found(self) -> bool:
        return self.method in ("mpn", "farnell", "type_value_package", "type_value", "outside")

    @property
    def not_placed(self) -> bool:
        return self.method == "not_placed"

    @property
    def refs_text(self) -> str:
        return ", ".join(self.refs)

    def warning_texts(self) -> List[str]:
        return [f"{', '.join(refs)}: {message}" for message, refs in self.warnings.items()]

    @property
    def mpn_or_value(self) -> str:
        """MPN to copy: the MPN, or the value if it is one ("W5500", not "10k")."""
        if self.mpn:
            return self.mpn
        if self.type in PASSIVE_TYPES and parse_value(self.value) is not None:
            return ""
        return self.value

    @property
    def search_term(self) -> str:
        """What to search on Farnell: order code, else MPN, else "résistance 33R 0805"."""
        if self.farnell:
            return self.farnell
        if self.mpn_or_value:
            return self.mpn_or_value
        words = [_SEARCH_WORDS.get(self.type, ""), self.value, self.package]
        return " ".join(m for m in words if m)

    def line_text(self) -> str:
        """Whole line, tab-separated (can be pasted in a spreadsheet)."""
        return "\t".join(
            [self.bin, str(self.quantity), self.refs_text, self.value, self.package,
             self.ratings.text(), self.mpn, self.farnell]
        )


def _sort_key(l: BomLine):
    """Found, by bin (cabinet in drawer order, then BOARD…), then not found, then DNP."""
    if l.not_placed:
        return (3, [], ref_sort_key(l.refs[0]))
    if not l.found:
        return (2, [], ref_sort_key(l.refs[0]))
    first_bin = l.bin.split(",")[0].strip()
    d = split_bin(first_bin)
    if d:
        return (0, [d[0], d[1]], ref_sort_key(l.refs[0]))
    return (1, [first_bin], ref_sort_key(l.refs[0]))


def group_parts(results: List[Result]) -> List[BomLine]:
    groups: Dict[tuple, BomLine] = {}
    for r in results:
        c = r.part
        mpn = c.mpn or (r.entry.mpn if r.entry else "")
        farnell, source = r.farnell_source
        # Non-passive with an MPN: the value is often just a label (test points "TP5V", "TPAD1"…), so
        # group by MPN. Passives: by value (an MPN that does not fit is reported).
        if mpn and c.type not in PASSIVE_TYPES:
            value_part = ("mpn",)
        else:
            value_part = value_key(c.value, c.type)
        ratings = c.ratings
        key = (r.bin, r.method, c.type, value_part, c.package, mpn.upper(), farnell, ratings)
        line = groups.get(key)
        if line is None:
            line = groups[key] = BomLine(
                refs=[], type=c.type, value=c.value, package=c.package, footprint=c.footprint,
                mpn=mpn, bin=r.bin, farnell=farnell, farnell_source=source, method=r.method,
                ratings=ratings,
            )
        elif value_part == ("mpn",) and c.value not in line.value.split(", "):
            line.value = f"{line.value}, {c.value}"
        line.refs.append(c.ref)
        for a in r.warnings:
            line.warnings.setdefault(a, []).append(c.ref)

    for l in groups.values():
        l.refs.sort(key=ref_sort_key)
        for refs in l.warnings.values():
            refs.sort(key=ref_sort_key)
    return sorted(groups.values(), key=_sort_key)


# --------------------------------------------------------------------------------------
# Missing Farnell codes (API)
# --------------------------------------------------------------------------------------


def lines_without_code(lines: List[BomLine]) -> List[BomLine]:
    """Lines to place that have no Farnell code."""
    return [l for l in lines if not l.not_placed and not l.farnell]


def product_mismatches(l: BomLine, product) -> List[str]:
    """Differences between a BOM line and the Farnell product found for its MPN.

    The MPN of a symbol is sometimes wrong (copied from another part): only order it if the type,
    the value (passives) and the imperial size (0603, 0805…) fit the footprint, and if its voltage,
    tolerance, technology and power are suitable (fields of the symbol).
    `product` has the attributes sku, type, value, package (farnell_api.Product).
    """
    from .matching import EQUIVALENT_TYPES, normalize_package

    problems = []
    tl = EQUIVALENT_TYPES.get(l.type, l.type)
    tp = EQUIVALENT_TYPES.get(product.type, product.type)
    if tl and tp and tl != tp:
        problems.append(f"type {product.type} ≠ {l.type}")
    if l.type in PASSIVE_TYPES:
        vl, vp = parse_value(l.value), parse_value(product.value)
        if vl is not None and vp is not None and f"{vl:.6g}" != f"{vp:.6g}":
            problems.append(f"value {product.value} ≠ {l.value}")
    bp = normalize_package(product.package)
    if re.fullmatch(r"\d{4}", l.package or "") and re.fullmatch(r"\d{4}", bp) and bp != l.package:
        problems.append(f"package {bp} ≠ {l.package}")
    product_ratings = getattr(product, "ratings", None)
    if product_ratings is not None:
        problems.extend(l.ratings.conflicts(product_ratings))
    return problems


def check_farnell(lines: List[BomLine], check) -> List[str]:
    """Checks that the Farnell codes already known (Farnell/Supplier_Ref field of the symbol,
    farnell column of bacs.csv) can still be ordered.

    `check(code)` returns the Farnell product (attribute `available`), or None if Farnell does not
    know the code (or if it is an RS, Mouser… code), and raises an exception if the API is
    unavailable: the codes not checked are then kept as they are.
    A valid code is kept (no search by MPN); an outdated code is removed from the line, with a
    warning, so that fill_farnell looks for a replacement with the MPN.
    Returns the messages to show.
    """
    messages = []
    seen: Dict[str, object] = {}
    checked = outdated = 0
    for l in lines:
        if l.not_placed or not l.farnell or l.farnell_source not in ("symbol", "stock"):
            continue
        code = l.farnell.strip().upper()
        if code not in seen:
            try:
                seen[code] = check(code)
            except Exception as exc:  # API unavailable: codes kept without a check
                messages.append(f"Check of the Farnell codes interrupted: {exc}")
                break
        product = seen[code]
        checked += 1
        if product is not None and getattr(product, "available", True):
            continue
        reason = f"no longer available ({product.status})" if product is not None else "not found at Farnell"
        source = "symbol" if l.farnell_source == "symbol" else "bacs.csv"
        l.warnings[f"Farnell code {l.farnell} ({source}) outdated: {reason}"] = list(l.refs)
        l.farnell, l.farnell_source = "", ""
        outdated += 1
    if checked:
        messages.insert(0, f"{checked} existing Farnell code(s) checked, {outdated} outdated.")
    return messages


def fill_farnell(lines: List[BomLine], find) -> List[str]:
    """Finds the Farnell code of the lines that have none, from their exact MPN.

    `find(mpn)` returns the Farnell product (sku, type, value, package) or None, and raises an
    exception if the API is unavailable: stop there and keep what was found.
    A product that does not fit the footprint is not used (warning on the line).
    Returns the messages to show.
    """
    messages = []
    seen: Dict[str, object] = {}
    for l in lines_without_code(lines):
        mpn = l.mpn_or_value
        if not mpn:
            continue
        if mpn.upper() not in seen:
            try:
                seen[mpn.upper()] = find(mpn)
            except Exception as exc:  # API unavailable: keep what was found
                messages.append(f"Farnell search interrupted: {exc}")
                break
        product = seen[mpn.upper()]
        if not product:
            continue
        if not getattr(product, "available", True):
            l.warnings[f"Farnell code {product.sku} rejected for {mpn}: {product.status}"] = list(l.refs)
            continue
        problems = product_mismatches(l, product)
        if problems:
            warning = f"Farnell code {product.sku} rejected for {mpn}: " + ", ".join(problems)
            l.warnings[warning] = list(l.refs)
            continue
        l.farnell, l.farnell_source = product.sku, "api"
    found_entries = sum(1 for l in lines if l.farnell_source == "api")
    rejected = sum(1 for l in lines for a in l.warnings if a.startswith("Farnell code") and " rejected for " in a)
    if found_entries:
        messages.insert(0, f"{found_entries} Farnell code(s) found with the API.")
    if rejected:
        messages.append(f"{rejected} Farnell code(s) rejected: wrong or outdated MPN (see Warnings).")
    return messages


# --------------------------------------------------------------------------------------
# CSV BOM for Farnell
# --------------------------------------------------------------------------------------

FARNELL_BOM_HEADER = [
    "Farnell code", "Quantity", "Qty per board", "References", "Value", "Package", "Ratings",
    "Footprint", "MPN", "Bin",
]


def write_farnell_bom(path, lines: List[BomLine], board_count: int = 1) -> int:
    """BOM to import at Farnell (BOM upload tool: code + quantity columns).

    Lines not placed are left out; lines without a Farnell code are kept (empty code) so that no
    part is forgotten. UTF-8 with a BOM mark, so that Excel reads the accents.
    Returns the number of lines written.
    """
    import csv
    from pathlib import Path

    placed = [l for l in lines if not l.not_placed]
    # Lines with a code first (ready to order), then those without.
    placed.sort(key=lambda l: not l.farnell)
    with open(Path(path), "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(FARNELL_BOM_HEADER)
        for l in placed:
            writer.writerow([
                l.farnell, l.quantity * board_count, l.quantity, l.refs_text, l.value,
                l.package, l.ratings.text(), l.footprint, l.mpn_or_value, l.bin,
            ])
    return len(placed)


# --------------------------------------------------------------------------------------
# Extra data for iBom (--extra-data-file)
# --------------------------------------------------------------------------------------

#: Fields that the plugin adds to the iBom.
IBOM_FIELDS = ["Bin", "Farnell", "MPN"]
IBOM_DNP_FIELD = "kicad_dnp"


def write_extra_data(path, lines: List[BomLine], fields_by_ref: Dict[str, Dict[str, str]]) -> None:
    """XML file in the format of KiCad's BOM export, read by iBom (--extra-data-file).

    iBom then takes *all* its extra fields from this file: so copy the fields of the footprints,
    then add Bin, Farnell, MPN and the DNP mark.
    """
    from xml.etree import ElementTree as ET

    root = ET.Element("export", version="E")
    parts = ET.SubElement(root, "components")
    for l in lines:
        for ref in l.refs:
            fields = dict(fields_by_ref.get(ref, {}))
            for name in ("Reference", "Value", "Footprint"):
                fields.pop(name, None)
            fields.update({"Bin": l.bin, "Farnell": l.farnell, "MPN": l.mpn_or_value})
            if l.not_placed:
                fields[IBOM_DNP_FIELD] = "DNP"
            comp = ET.SubElement(parts, "comp", ref=ref)
            ET.SubElement(comp, "value").text = l.value
            ET.SubElement(comp, "footprint").text = l.footprint
            fields_node = ET.SubElement(comp, "fields")
            for name, value in fields.items():
                ET.SubElement(fields_node, "field", name=name).text = value
    ET.ElementTree(root).write(str(path), encoding="utf-8", xml_declaration=True)
