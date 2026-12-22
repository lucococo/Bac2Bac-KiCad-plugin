"""Normalizes values and packages, and finds the parts in the stock.

Pure Python (standard library only, no KiCad): it must run in KiCad's own Python and stay easy to
test with pytest.

A part is looked up in this order:
1. the MPN (field "MPN" of the footprint, or "Value" for non-passive parts);
2. the Farnell code;
3. the type + normalized value + package;
4. for a non-passive part, the type + value, on the lines of bacs.csv without a package.

The Bac2Bac app applies the same rules (renderer/matching.js). The cases that both must pass are in
tests/matching_cases.json (test/matching_cases.json in the app): change the rules and the cases on
both sides at the same time.

Ratings (optional columns of bacs.csv: voltage, tolerance, technology, power): among the lines with
the same type, value and package, only those compatible with what the part requires are kept
(voltage and power at least equal, tolerance at most equal, same technology). An empty rating, on
either side, excludes nothing.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

# --------------------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------------------

#: Types whose value is a physical quantity, compared as a number (4k7 == 4.7k).
PASSIVE_TYPES = frozenset({"R", "C", "L", "FB", "Y", "RN", "CN"})

#: Equivalent reference prefixes.
TYPE_ALIASES = {"IC": "U"}

#: Field names accepted for the MPN (case-insensitive).
#: All are tried, in this order (some symbols have several, with different values).
MPN_FIELDS = (
    "MPN",
    "Manufacturer Part Number",
    "Manufacturer_Part_Number",
    "Ref_manufacturer",
    "Ref_manfacturer",  # typing error found in existing symbols
    "Mfr PN",
    "MFR_PN",
    "PartNumber",
    "Part Number",
)

#: Place of the parts kept outside the cabinet (connectors…): the production box of the board.
OUTSIDE_LABEL = "BOARD"

#: Values that mean "not placed".
NOT_PLACED_VALUES = frozenset({"DNP", "DNF", "DNI", "NC", "N/C", "NP", "NM", "NOPOP"})

#: Types considered equivalent when checking an MPN.
EQUIVALENT_TYPES = {"LED": "D"}

#: Field names accepted for the Farnell order code.
FARNELL_FIELDS = (
    "Farnell",
    "Farnell PN",
    "Farnell_PN",
    "Farnell Ref",
    "Farnell_Ref",
    "Code Farnell",
    "Supplier_Ref",  # same role as Farnell (case-insensitive: supplier_ref…)
    "Supplier Ref",
    "Ref_supplier",
)

#: KiCad fields read for the ratings (case-insensitive, in this order).
VOLTAGE_FIELDS = ("Tension", "Voltage", "Voltage Rating", "Rated Voltage", "Tension nominale")
TOLERANCE_FIELDS = ("Tolérance", "Tolerance", "Tol")
TECHNOLOGY_FIELDS = ("Technologie", "Technology", "Diélectrique", "Dielectrique", "Dielectric")
POWER_FIELDS = ("Puissance", "Power", "Power Rating", "Wattage")

#: Names of the ratings (= optional columns of bacs.csv).
RATINGS = ("voltage", "tolerance", "technology", "power")

#: Equivalent technologies (normalized name -> name used).
TECHNOLOGY_ALIASES = {
    "NP0": "C0G",
    "NPO": "C0G",
    "COG": "C0G",
    "COUCHEEPAISSE": "THICKFILM",
    "FILMEPAIS": "THICKFILM",
    "COUCHEMINCE": "THINFILM",
    "FILMMINCE": "THINFILM",
}

#: Dielectric of a ceramic capacitor written in the value ("100n X7R").
_DIELECTRIC_RE = re.compile(r"(?<![A-Za-z0-9])(C0G|NP0|NPO|X[5-8][RSTP]|Y5V|Z5U|U2J)(?![A-Za-z0-9])", re.I)

#: KiCad footprint prefixes to skip before the package ("C_0603…", "D_SOD-123"…).
_FOOTPRINT_PREFIXES = frozenset(
    {"R", "C", "L", "D", "LED", "CP", "F", "FB", "FUSE", "CRYSTAL", "SMD"}
)

#: Equivalent packages (long name -> usual name).
PACKAGE_ALIASES = {
    "SOT-23-3": "SOT-23",
    "SOT-223-3": "SOT-223",
}

_MULTIPLIERS = {
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,  # lower case = milli
    "M": 1e6,  # upper case = mega
    "meg": 1e6,
    "k": 1e3,
    "g": 1e9,
    "r": 1.0,
    "": 1.0,
}

# Number, optional multiplier, digits after the multiplier (4k7, 2R2), optional unit, then the end
# or a separator ("100n/50V", "10uF 25V", "10k 1%").
# No re.IGNORECASE: "m" (milli) and "M" (mega) must stay different.
_VALUE_RE = re.compile(
    r"""
    ^(?P<whole>\d+)(?:\.(?P<decimals>\d+))?
    \s*
    (?P<mult>[Mm][Ee][Gg]|[pPnNuUmkKMgGrR])?
    (?P<tail>\d{1,3})?
    \s*
    (?P<unite>[Oo][Hh][Mm][Ss]?|Ω|[Hh][Zz]|[Ff]|[Hh])?
    (?=$|[\s/_;@(±%-])
    """,
    re.VERBOSE,
)

_EP_RE = re.compile(r"-\d*EP$")  # "QFN-32-1EP" -> "QFN-32"


# --------------------------------------------------------------------------------------
# Normalization
# --------------------------------------------------------------------------------------


def parse_value(text: Optional[str]) -> Optional[float]:
    """Converts a part value to an SI number, or None if it is not a quantity.

    >>> parse_value("4k7"), parse_value("100 nF"), parse_value("2R2"), parse_value("1M")
    (4700.0, 1e-07, 2.2, 1000000.0)
    """
    if not text:
        return None
    s = text.strip().replace("µ", "u").replace("μ", "u")
    s = re.sub(r"(\d),(\d)", r"\1.\2", s)  # decimal comma: "4,7k"
    m = _VALUE_RE.match(s)
    if not m:
        return None
    whole, decimals, mult, tail = m.group("whole", "decimals", "mult", "tail")
    if decimals and tail:  # "4.7k5": ambiguous
        return None
    mult = mult or ""
    key = mult if mult in ("M",) else mult.lower()
    factor = _MULTIPLIERS[key]
    return float(f"{whole}.{decimals or tail or 0}") * factor


def _round(v: float) -> float:
    """Rounds to 6 significant digits, to compare 0.1u and 100n without floating-point trouble."""
    return float(f"{v:.6g}")


def normalize_type(ref_or_type: Optional[str]) -> str:
    '''"R12" -> "R", "LED3" -> "LED", "IC1" -> "U", "c" -> "C".'''
    if not ref_or_type:
        return ""
    m = re.match(r"[A-Za-z]+", ref_or_type.strip())
    if not m:
        return ""
    t = m.group(0).upper()
    return TYPE_ALIASES.get(t, t)


def value_key(text: Optional[str], type_: str) -> Tuple[str, object]:
    """Key used to compare a value.

    For passives, the rounded number ("4k7" and "4.7k" give the same key); otherwise, or if the
    value is not readable, the text in upper case without spaces.
    """
    text = (text or "").strip()
    if normalize_type(type_) in PASSIVE_TYPES:
        v = parse_value(text)
        if v is not None:
            return ("num", _round(v))
    return ("txt", re.sub(r"\s+", "", text).upper())


def normalize_package(text: Optional[str]) -> str:
    """Gets the package from a KiCad footprint name (a package stays the same).

    "Capacitor_SMD:C_0603_1608Metric" -> "0603",
    "Package_QFP:LQFP-48_7x7mm_P0.5mm" -> "LQFP-48", "0603" -> "0603".
    """
    if not text:
        return ""
    name = text.strip().rsplit(":", 1)[-1]  # remove the library
    tokens = [j for j in name.split("_") if j]
    while len(tokens) > 1 and tokens[0].upper() in _FOOTPRINT_PREFIXES:
        tokens.pop(0)
    if not tokens:
        return ""
    first = tokens[0]
    if re.fullmatch(r"\d{4}", first):  # imperial size 0402, 0603, 0805, 1206…
        return first
    if not re.search(r"\d", first) and len(tokens) > 1:  # "Elec_6.3x5.4", "Axial_DIN0207"
        first = f"{first}_{tokens[1]}"
    package = _EP_RE.sub("", first.upper())
    # IPC-7351 name of a SOT-23 (0.95 mm pitch): "SOT95P280X90-5N" -> "SOT-23-5".
    m = re.fullmatch(r"SOT95P\d+X\d+-(\d)N", package)
    if m:
        package = "SOT-23" if m.group(1) == "3" else f"SOT-23-{m.group(1)}"
    return PACKAGE_ALIASES.get(package, package)


# --- Ratings --------------------------------------------------------------------------

_NUMBER = r"(?P<whole>\d+)(?:[.,](?P<decimals>\d+))?"
_BEFORE = r"(?<![A-Za-z0-9.])(?<!\d,)"  # not stuck to a word: "TP5V" is not a voltage
_RATING_MULTIPLIERS = {"": 1.0, "m": 1e-3, "k": 1e3, "K": 1e3}


def _bare_number(text: str) -> Optional[float]:
    m = re.fullmatch(r"\s*[±+]?\s*(\d+(?:[.,]\d+)?)\s*", text)
    return float(m.group(1).replace(",", ".")) if m else None


def _parse_quantity(text: Optional[str], unit: str, bare: bool) -> Optional[float]:
    """First "number [m|k] unit" quantity of the text ("6V3" = 6.3 V).

    `bare`: a number alone is accepted (dedicated field: "50" in the voltage column).
    """
    if not text:
        return None
    if bare:
        v = _bare_number(text)
        if v is not None:
            return v
    m = re.search(
        rf"{_BEFORE}{_NUMBER}\s*(?P<mult>[mkK]?){unit}(?P<tail>\d*)(?![A-Za-z0-9])", text
    )
    if not m:
        return None
    whole, decimals, mult, tail = m.group("whole", "decimals", "mult", "tail")
    if decimals and tail:
        return None
    return float(f"{whole}.{decimals or tail or 0}") * _RATING_MULTIPLIERS[mult]


def parse_voltage(text: Optional[str], bare: bool = True) -> Optional[float]:
    """Voltage in volts: "50V", "50 VDC", "6V3", "2.5kV", "50" (if `bare`)."""
    return _parse_quantity(text, r"[Vv](?:DC|AC|dc|ac)?", bare)


def parse_power(text: Optional[str], bare: bool = True) -> Optional[float]:
    """Power in watts: "0.25W", "250mW", "1/4W", "0.25" (if `bare`)."""
    if text:
        m = re.search(rf"{_BEFORE}(\d+)\s*/\s*(\d+)\s*[Ww](?![A-Za-z])", text)
        if m and int(m.group(2)):
            return int(m.group(1)) / int(m.group(2))
    return _parse_quantity(text, r"[Ww]", bare)


def parse_tolerance(text: Optional[str], bare: bool = True) -> Optional[float]:
    """Tolerance in %: "1%", "±0.1 %", "5" (if `bare`)."""
    if not text:
        return None
    if bare:
        v = _bare_number(text)
        if v is not None:
            return v
    m = re.search(rf"{_BEFORE}(\d+(?:[.,]\d+)?)\s*%", text)
    return float(m.group(1).replace(",", ".")) if m else None


def normalize_technology(text: Optional[str]) -> str:
    """Comparison key: "x7r" -> "X7R", "NP0" -> "C0G", "Thick film" -> "THICKFILM"."""
    t = unicodedata.normalize("NFKD", (text or "").strip().upper())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\(.*?\)", "", t)  # "Film épais (Double Face)"
    t = re.sub(r"[\s_\-/]+", "", t)
    return TECHNOLOGY_ALIASES.get(t, t)


def _g(v: float) -> str:
    return f"{_round(v):g}"


def format_rating(name: str, text: Optional[str]) -> str:
    """Standard writing of a rating for bacs.csv: "50 V" -> "50V", "±1 %" -> "1%",
    "1/4W" -> "0.25W", "np0" -> "C0G". Unreadable text: unchanged (without spaces around it)."""
    text = (text or "").strip()
    if not text:
        return ""
    if name == "technology":
        if _DIELECTRIC_RE.fullmatch(text):
            return normalize_technology(text)
        return text
    parse, unit = {
        "voltage": (parse_voltage, "V"),
        "tolerance": (parse_tolerance, "%"),
        "power": (parse_power, "W"),
    }[name]
    v = parse(text)
    return f"{_g(v)}{unit}" if v is not None else text


@dataclass(frozen=True)
class Ratings:
    """Normalized ratings (None / "" = not specified)."""

    voltage: Optional[float] = None  # V
    tolerance: Optional[float] = None  # %
    technology: str = ""  # normalized key (X7R, C0G, THICKFILM…)
    power: Optional[float] = None  # W

    @classmethod
    def from_texts(cls, voltage="", tolerance="", technology="", power="") -> "Ratings":
        return cls(
            voltage=_round_or_none(parse_voltage(voltage)),
            tolerance=_round_or_none(parse_tolerance(tolerance)),
            technology=normalize_technology(technology),
            power=_round_or_none(parse_power(power)),
        )

    def __bool__(self) -> bool:
        return any(getattr(self, n) for n in RATINGS)

    def text(self) -> str:
        '''"50V 10% X7R 0.25W" (only the ratings that are specified).'''
        pieces = [
            self.voltage and f"{_g(self.voltage)}V",
            self.tolerance and f"{_g(self.tolerance)}%",
            self.technology,
            self.power and f"{_g(self.power)}W",
        ]
        return " ".join(m for m in pieces if m)

    def conflicts(self, offer: "Ratings") -> List[str]:
        """What makes `offer` (stock line, product) unusable for these requirements."""
        problems = []
        if self.voltage and offer.voltage and offer.voltage < self.voltage:
            problems.append(f"voltage {_g(offer.voltage)}V < {_g(self.voltage)}V")
        if self.tolerance and offer.tolerance and offer.tolerance > self.tolerance:
            problems.append(f"tolerance {_g(offer.tolerance)}% > {_g(self.tolerance)}%")
        if self.power and offer.power and offer.power < self.power:
            problems.append(f"power {_g(offer.power)}W < {_g(self.power)}W")
        if self.technology and offer.technology and offer.technology != self.technology:
            problems.append(f"technology {offer.technology} ≠ {self.technology}")
        return problems

    def rank(self, offer: "Ratings") -> Tuple[int, int]:
        """Rank of the compatible offers: those that confirm the required ratings first, then
        exact values before higher ones (50V where 16V is required)."""
        unknown = sum(1 for n in RATINGS if getattr(self, n) and not getattr(offer, n))
        above = sum(
            1
            for n in ("voltage", "tolerance", "power")
            if getattr(self, n) and getattr(offer, n) and getattr(offer, n) != getattr(self, n)
        )
        return unknown, above


def _round_or_none(v: Optional[float]) -> Optional[float]:
    return _round(v) if v is not None else None


def normalize_mpn(text: Optional[str]) -> str:
    """MPN to compare: upper case, without spaces."""
    return re.sub(r"\s+", "", text or "").upper()


def read_fields(fields: Mapping[str, str], names: Iterable[str]) -> List[str]:
    """Distinct non-empty values of the fields `names`, in this order, case-insensitive."""
    index = {k.strip().lower(): v for k, v in fields.items()}
    values: List[str] = []
    for name in names:
        v = (index.get(name.lower()) or "").strip()
        if v and v not in ("~", "-") and v not in values:
            values.append(v)
    return values


def read_field(fields: Mapping[str, str], names: Iterable[str]) -> str:
    """First non-empty field among `names`, case-insensitive."""
    values = read_fields(fields, names)
    return values[0] if values else ""


# --------------------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One line of bacs.csv."""

    bin: str
    type: str = ""
    value: str = ""
    package: str = ""
    mpn: str = ""
    farnell: str = ""
    line: int = 0  # line number in the CSV, for the messages
    voltage: str = ""
    tolerance: str = ""
    technology: str = ""
    power: str = ""

    @property
    def ratings(self) -> Ratings:
        return Ratings.from_texts(self.voltage, self.tolerance, self.technology, self.power)


@dataclass
class Part:
    """A part read from the PCB (made by kicad_adapter)."""

    ref: str
    value: str = ""
    footprint: str = ""
    fields: Dict[str, str] = field(default_factory=dict)
    dnp: bool = False  # KiCad attribute "dnp" or "exclude_from_bom"

    @property
    def not_placed(self) -> bool:
        return self.dnp or self.value.strip().upper() in NOT_PLACED_VALUES

    @property
    def type(self) -> str:
        return normalize_type(self.ref)

    @property
    def package(self) -> str:
        return normalize_package(self.footprint)

    @property
    def mpn(self) -> str:
        return read_field(self.fields, MPN_FIELDS)

    @property
    def farnell(self) -> str:
        return read_field(self.fields, FARNELL_FIELDS)

    @property
    def ratings(self) -> Ratings:
        """Required ratings: dedicated fields (Voltage, Tolerance, Technology, Power…), else what
        the value of a passive says ("100n/50V X7R", "10k 1% 0.25W").
        A quantity put in the Technology field ("0.25W") counts for what it is."""
        passive = self.type in PASSIVE_TYPES
        techno = read_field(self.fields, TECHNOLOGY_FIELDS)
        free_texts = ([self.value] if passive else []) + ([techno] if techno else [])
        parsers = (parse_voltage, parse_tolerance, parse_power)

        def find(fields, parse):
            for v in read_fields(self.fields, fields):
                r = parse(v, bare=True)
                if r is not None:
                    return _round(r)
            for t in free_texts:
                r = parse(t, bare=False)
                if r is not None:
                    return _round(r)
            return None

        if techno and any(p(techno, bare=False) is not None for p in parsers):
            techno = ""
        if not techno and passive:
            m = _DIELECTRIC_RE.search(self.value)
            techno = m.group(0) if m else ""
        return Ratings(
            voltage=find(VOLTAGE_FIELDS, parse_voltage),
            tolerance=find(TOLERANCE_FIELDS, parse_tolerance),
            technology=normalize_technology(techno),
            power=find(POWER_FIELDS, parse_power),
        )

    def mpn_candidates(self) -> List[str]:
        """MPNs to try, in this order: MPN fields, then Value if it is not a quantity
        ("STM32G431CBT6", "TSX3225-25MHz", but not "100n")."""
        candidates = read_fields(self.fields, MPN_FIELDS)
        value_is_quantity = self.type in PASSIVE_TYPES and parse_value(self.value) is not None
        if self.value and not value_is_quantity and self.value not in candidates:
            candidates.append(self.value)
        return candidates


@dataclass
class Result:
    part: Part
    candidates: List[Entry] = field(default_factory=list)
    method: str = ""  # "mpn", "farnell", "type_value_package", "type_value", "outside", "not_placed" or "" if not found
    warnings: List[str] = field(default_factory=list)  # differences to report
    outside_label: str = OUTSIDE_LABEL

    @property
    def found(self) -> bool:
        return self.method == "outside" or bool(self.candidates)

    @property
    def entry(self) -> Optional[Entry]:
        return self.candidates[0] if self.candidates else None

    @property
    def bin(self) -> str:
        """Bin(s) of the part: "A17", "A17, A18" if there are several, "?" if not found, "DNP" if
        not placed, "BOARD" if kept outside the cabinet (connectors…)."""
        if self.method == "not_placed":
            return "DNP"
        if self.method == "outside":
            return self.outside_label
        if not self.candidates:
            return "?"
        bins = list(dict.fromkeys(e.bin for e in self.candidates))
        return ", ".join(bins)

    @property
    def farnell(self) -> str:
        return self.farnell_source[0]

    @property
    def farnell_source(self) -> Tuple[str, str]:
        """(code, source): field of the symbol, else farnell column of the CSV, else ("", "")."""
        code = self.part.farnell
        if code:
            return code, "symbol"
        for e in self.candidates:
            if e.farnell:
                return e.farnell, "stock"
        return "", ""


# --------------------------------------------------------------------------------------
# Search
# --------------------------------------------------------------------------------------

Key = Tuple[str, Tuple[str, object], str]


def part_key(type_: str, value: str, package: str) -> Optional[Key]:
    """Type + value + package key; None if one of them is missing (a line "U,,SOT-23-5" can only
    be found by its MPN)."""
    t = normalize_type(type_)
    b = normalize_package(package)
    if not t or not b or not (value or "").strip():
        return None
    return (t, value_key(value, t), b)


def mismatches(part: Part, entry: Entry) -> Tuple[List[str], List[str]]:
    """Compares a part with a stock line found by its MPN.

    Returns (blocking, minor):
    - blocking: different type or value, the MPN of the symbol is probably wrong (copied from
      another part) and the match by MPN is rejected;
    - minor: different package, the match is kept but reported.
    """
    blocking, minor = [], []
    tc = EQUIVALENT_TYPES.get(part.type, part.type)
    te = normalize_type(entry.type)
    te = EQUIVALENT_TYPES.get(te, te)
    if te and tc and te != tc:
        blocking.append(f"type {part.type} ≠ {entry.type} (bin {entry.bin})")
    if part.type in PASSIVE_TYPES and entry.value:
        vc, ve = parse_value(part.value), parse_value(entry.value)
        if vc is not None and ve is not None and _round(vc) != _round(ve):
            blocking.append(
                f"value {part.value} ≠ {entry.value} (bin {entry.bin})"
            )
    be = normalize_package(entry.package)
    if be and part.package and be != part.package:
        minor.append(f"package {part.package} ≠ {be} (bin {entry.bin})")
    minor.extend(f"{e} (bin {entry.bin})" for e in part.ratings.conflicts(entry.ratings))
    return blocking, minor


class Index:
    """Index of the stock, built once, then queried for each part."""

    def __init__(self, entries: Iterable[Entry], outside_types: Iterable[str] = (),
                 outside_label: str = OUTSIDE_LABEL):
        """`outside_types`: types (reference prefixes, "J"…) never kept in the cabinet: their bin is
        always BOARD, and the stock is only used to find their Farnell code."""
        self.entries = list(entries)
        self.outside_label = outside_label
        self.outside_types = frozenset(normalize_type(t) for t in outside_types)
        self.by_mpn: Dict[str, List[Entry]] = defaultdict(list)
        self.by_farnell: Dict[str, List[Entry]] = defaultdict(list)
        self.by_key: Dict[Key, List[Entry]] = defaultdict(list)
        self.by_value: Dict[tuple, List[Entry]] = defaultdict(list)  # non-passives without a package
        for e in self.entries:
            mpn = normalize_mpn(e.mpn)
            if mpn:
                self.by_mpn[mpn].append(e)
            farnell = normalize_mpn(e.farnell)
            if farnell:
                self.by_farnell[farnell].append(e)
            key = part_key(e.type, e.value, e.package)
            if key:
                self.by_key[key].append(e)
            t = normalize_type(e.type)
            if t and t not in PASSIVE_TYPES and e.value and not normalize_package(e.package):
                self.by_value[(t, value_key(e.value, t))].append(e)

    def find(self, part: Part) -> Result:
        if part.not_placed:
            return Result(part, method="not_placed")
        r = self._find(part)
        if part.type in self.outside_types:
            return Result(part, r.candidates, "outside", r.warnings, self.outside_label)
        return r

    def _find(self, part: Part) -> Result:
        warnings: List[str] = []
        for mpn in part.mpn_candidates():
            valid = self._by_code(part, self.by_mpn, mpn, "MPN", warnings)
            if valid:
                return Result(part, valid, "mpn", warnings)
        valid = self._by_code(part, self.by_farnell, part.farnell, "Farnell code", warnings)
        if valid:
            return Result(part, valid, "farnell", warnings)
        key = part_key(part.ref, part.value, part.footprint)
        if key:
            found_entries = self.by_key.get(key, [])
            required = part.ratings
            compatible, excluded = [], []
            for e in found_entries:
                conflicts = required.conflicts(e.ratings)
                if conflicts:
                    excluded.append(f"bin {e.bin} excluded: " + ", ".join(conflicts))
                else:
                    compatible.append(e)
            if compatible:
                compatible.sort(key=lambda e: required.rank(e.ratings))  # stable sort
                return Result(part, compatible, "type_value_package", warnings)
            warnings.extend(excluded)  # only reported if no bin is suitable
        named = self.by_value.get((part.type, value_key(part.value, part.type)))
        if named:
            return Result(part, list(named), "type_value", warnings)
        return Result(part, warnings=warnings)

    @staticmethod
    def _by_code(part, index, code: str, name: str, warnings: List[str]) -> List[Entry]:
        """Lines with this MPN or Farnell code, without those of another type or value."""
        valid = []
        for e in index.get(normalize_mpn(code), []):
            blocking, minor = mismatches(part, e)
            if blocking:
                warnings.append(f"{name} {code} ignored: " + ", ".join(blocking))
            else:
                warnings.extend(f"{name} {code}: {m}" for m in minor)
                valid.append(e)
        return valid

    def find_all(self, parts: Iterable[Part]) -> List[Result]:
        return [self.find(c) for c in parts]
