"""Client of the element14 / Farnell Product Search API, with a local cache.

- Search by Farnell order code (``id:``) or by MPN (``manuPartNum:``, which also returns the MPNs
  that *start with* the term: the exact ones are filtered).
- Answers are cached in a JSON file: a term already searched makes no new call, and the tool still
  works offline.
- Without an API key or a network, the functions raise FarnellError and the caller falls back to
  manual entry. The key never appears in the messages nor in the cache.

Command line, for a trial:
    python farnell_api.py 1828921
    python farnell_api.py RC0805FR-0710KL
"""

from __future__ import annotations

if __name__ == "__main__" and not __package__:
    # Run as a script ("python farnell_api.py"): attach it to the package for the relative imports
    # (the folder must be named bac2bac_kicad, as in KiCad).
    import sys as _sys
    from pathlib import Path as _Path

    _here = _Path(__file__).resolve().parent
    _sys.path.insert(0, str(_here.parent))
    __package__ = _here.name

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Union

from .matching import Ratings, format_rating, normalize_package, normalize_mpn

API_URL = "https://api.element14.com/catalog/products"
MIN_INTERVAL = 0.6  # s between two calls (rate limit of the API)

#: A Farnell order code: 6 to 8 digits, sometimes with a suffix ("1828921RL").
FARNELL_CODE_RE = re.compile(r"\d{6,8}[A-Z]{0,3}", re.IGNORECASE)


#: Farnell statuses of a code that can no longer be ordered (DIRECT_SHIP still can).
OUTDATED_STATUSES = frozenset({"NO_LONGER_MANUFACTURED", "NO_LONGER_STOCKED"})

#: Maximum age (days) of a cached answer when checking that a code still exists.
MAX_CHECK_AGE = 7


class FarnellError(RuntimeError):
    """API unavailable (no key, no network, key refused…)."""


def is_farnell_code(text: str) -> bool:
    return bool(FARNELL_CODE_RE.fullmatch(text.strip()))


def search_url(term: str, store: str = "fr.farnell.com") -> str:
    """Search page of the Farnell site (for the browser, no API key needed)."""
    return f"https://{store}/search?st={urllib.parse.quote(term.strip())}"


# --------------------------------------------------------------------------------------
# Product
# --------------------------------------------------------------------------------------

#: Value attribute -> part type. French names too: fr.farnell.com answers in French.
_VALUE_ATTRIBUTES = {
    "résistance": "R",
    "resistance": "R",
    "capacité": "C",
    "capacitance": "C",
    "inductance": "L",
}

#: Words of the category (Farnell description) -> type, in priority order.
_CATEGORIES = [
    ("ferrite", "FB"),
    ("résistance", "R"),
    ("resistor", "R"),
    ("condensateur", "C"),
    ("capacitor", "C"),
    ("inductance", "L"),
    ("inducteur", "L"),
    ("inductor", "L"),
    ("led", "D"),
    ("diode", "D"),
    ("mosfet", "Q"),
    ("transistor", "Q"),
    ("quartz", "Y"),
    ("cristal", "Y"),
    ("crystal", "Y"),
    ("résonateur", "Y"),
    ("connecteur", "J"),
    ("embase", "J"),
    ("connector", "J"),
]


@dataclass
class Product:
    sku: str  # Farnell order code
    mpn: str = ""
    manufacturer: str = ""
    description: str = ""
    stock: int = 0
    status: str = ""
    min_order: int = 1
    reel: bool = False  # True: re-reel (custom reel, extra charge)
    packaging: str = ""
    unit_price: Optional[float] = None  # price of the first price break
    attributes: Dict[str, str] = field(default_factory=dict)  # label -> "value unit"

    @classmethod
    def from_api(cls, p: dict) -> "Product":
        attributes = {}
        for a in p.get("attributes") or []:
            label = (a.get("attributeLabel") or "").replace("\xa0", " ").strip()
            value = (a.get("attributeValue") or "").strip()
            unit = (a.get("attributeUnit") or "").strip()
            if label and value and value != "-":
                attributes[label] = f"{value} {unit}".strip()
        price = p.get("prices") or []
        return cls(
            sku=str(p.get("sku", "")),
            mpn=p.get("translatedManufacturerPartNumber") or "",
            manufacturer=p.get("brandName") or p.get("vendorName") or "",
            description=p.get("displayName") or "",
            stock=int((p.get("stock") or {}).get("level") or p.get("inv") or 0),
            status=p.get("productStatus") or "",
            min_order=int(p.get("translatedMinimumOrderQuality") or 1),
            reel=bool(p.get("reeling")),
            packaging=p.get("unitOfMeasure") or "",
            unit_price=price[0].get("cost") if price else None,
            attributes=attributes,
        )

    @property
    def available(self) -> bool:
        """The code can still be ordered (still manufactured or stocked)."""
        return self.status.upper() not in OUTDATED_STATUSES

    @property
    def category(self) -> str:
        '''"MANUFACTURER - MPN - Category, details" -> "Category, details".'''
        pieces = self.description.split(" - ", 2)
        return pieces[-1] if len(pieces) == 3 else self.description

    @property
    def type(self) -> str:
        for label in self.attributes:
            t = _VALUE_ATTRIBUTES.get(label.lower())
            if t:
                return t
        cat = self.category.split(",")[0].lower()
        for word, t in _CATEGORIES:
            if re.search(rf"\b{re.escape(word)}\b", cat):
                return t
        if any(re.search(r"\b(CI|IC)\b", l) for l in self.attributes):
            return "U"
        return ""

    @property
    def value(self) -> str:
        '''"10 kohm" -> "10kohm" (then formatted by stock.format_value).'''
        for label, v in self.attributes.items():
            if label.lower() in _VALUE_ATTRIBUTES:
                return v.replace(" ", "")
        return ""

    @property
    def package(self) -> str:
        """First "package" attribute that is not a dimension: "0805 [2012 Metric]" -> 0805."""
        for label, v in self.attributes.items():
            l = label.lower()
            if not any(m in l for m in ("boîtier", "boitier", "package", "case")):
                continue
            if re.search(r"\d\s*mm\s*x", v.lower()):
                continue  # "3.2mm x 2.5mm x 2mm"
            return self._with_pin_count(normalize_package(re.sub(r"\s*\[.*?\]", "", v)))
        return ""

    def _attribute(self, *labels: str) -> str:
        index = {l.lower(): v for l, v in self.attributes.items()}
        for label in labels:
            if index.get(label):
                return index[label]
        return ""

    @property
    def rating_texts(self) -> Dict[str, str]:
        """Ratings of a passive, as written in bacs.csv ("100V", "10%", "X7R", "0.25W"); a rating
        that Farnell does not give is absent."""
        t = self.type
        if t not in ("R", "C", "L"):
            return {}
        raw = {
            "voltage": self._attribute("tension (dc)", "tension nominale", "tension") if t == "C" else "",
            "tolerance": self._attribute(
                "tolérance de capacité", "tolérance de résistance", "tolérance d'inductance", "tolérance"
            ),
            "technology": self._attribute("diélectrique", "technologie de résistance"),
            "power": self._attribute("puissance", "puissance nominale") if t == "R" else "",
        }
        return {name: format_rating(name, v) for name, v in raw.items() if v}

    @property
    def ratings(self) -> Ratings:
        return Ratings.from_texts(**self.rating_texts)

    def _with_pin_count(self, package: str) -> str:
        """Farnell gives "SOT-23" + "Nbre de broches: 5" (pin count) where KiCad says "SOT-23-5",
        and "SOIC" + 8 for "SOIC-8"."""
        m = re.match(r"\d+", self.attributes.get("Nbre de broches", ""))
        if not m:
            return package
        n = int(m.group(0))
        if package in ("SOT-23", "TSOT-23") and n != 3:
            return f"{package}-{n}"
        if re.fullmatch(r"(T?SSOP|SOIC|MSOP|VSSOP|TSSOP|[LT]QFP|V?QFN|W?DFN|SOP)", package):
            return f"{package}-{n}"
        return package

    def summary(self) -> str:
        price = f", {self.unit_price:.3f} €" if self.unit_price is not None else ""
        reel = " (re-reel)" if self.reel else ""
        return (
            f"{self.sku}{reel}: {self.manufacturer} {self.mpn}, stock {self.stock}, "
            f"min {self.min_order}{price}"
        )

    def info(self) -> Dict[str, str]:
        """Default answers for add_parts.py."""
        return {
            "farnell": self.sku,
            "mpn": self.mpn,
            "manufacturer": self.manufacturer,
            "description": self.category,
            "type": self.type,
            "value": self.value,
            "package": self.package,
            **self.rating_texts,
            "summary": self.summary(),
        }


def best_code(products: List[Product]) -> Optional[Product]:
    """Code to order for a prototype: in stock, stocked item, cut tape, small minimum order."""
    if not products:
        return None
    return min(
        products,
        key=lambda p: (
            p.stock <= 0,
            p.status != "STOCKED",
            p.reel,
            p.min_order,
            p.unit_price if p.unit_price is not None else float("inf"),
        ),
    )


def exact_mpns(products: List[Product], mpn: str) -> List[Product]:
    target = normalize_mpn(mpn)
    return [p for p in products if normalize_mpn(p.mpn) == target]


# --------------------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------------------


class FarnellClient:
    def __init__(
        self,
        key: str,
        store: str = "fr.farnell.com",
        cache: Optional[Union[str, Path]] = None,
        timeout: float = 10,
        open_url: Callable = urllib.request.urlopen,
        max_results: int = 20,
    ):
        self.key = (key or "").strip()
        self.store = store
        self.cache_path = Path(cache) if cache else None
        self.timeout = timeout
        self.open_url = open_url
        self.max_results = max_results
        self._last_call = 0.0
        self._cache: Dict[str, dict] = self._read_cache()

    @property
    def available(self) -> bool:
        return bool(self.key)

    # --- Searches ------------------------------------------------------------------

    def by_code(
        self, code: str, force: bool = False, max_age: Optional[int] = None
    ) -> Optional[Product]:
        products = self._find(f"id:{code.strip().upper()}", force, max_age)
        return products[0] if products else None

    def check_code(self, code: str) -> Optional[Product]:
        """Product of an existing code (symbol, bacs.csv), from a cache less than MAX_CHECK_AGE days
        old; None if it is not a Farnell code or if Farnell does not know it."""
        if not is_farnell_code(code):
            return None
        return self.by_code(code, max_age=MAX_CHECK_AGE)

    def by_mpn(self, mpn: str, force: bool = False) -> List[Product]:
        """All the products whose MPN starts with `mpn` (exact ones first)."""
        products = self._find(f"manuPartNum:{mpn.strip()}", force)
        exact = exact_mpns(products, mpn)
        return exact + [p for p in products if p not in exact]

    def code_for_mpn(self, mpn: str) -> Optional[Product]:
        """Best Farnell code for an exact MPN (None if no MPN is identical)."""
        return best_code(exact_mpns(self.by_mpn(mpn), mpn))

    # --- Call and cache ------------------------------------------------------------

    def _find(self, term: str, force: bool, max_age: Optional[int] = None) -> List[Product]:
        cache_key = f"{self.store}|{term.upper()}"
        if max_age is not None and cache_key in self._cache:
            force = force or self._cache_age(cache_key) > max_age
        if not force and cache_key in self._cache:
            return [Product(**p) for p in self._cache[cache_key]["products"]]
        try:
            products = self._call(term)
        except FarnellError:
            if cache_key in self._cache:  # offline: use the cache anyway
                return [Product(**p) for p in self._cache[cache_key]["products"]]
            raise
        self._cache[cache_key] = {"date": time.strftime("%Y-%m-%d"), "products": [asdict(p) for p in products]}
        self._write_cache()
        return products

    def _cache_age(self, cache_key: str) -> float:
        """Age in days of a cached answer (infinite if its date is missing or unreadable)."""
        try:
            date = time.mktime(time.strptime(self._cache[cache_key]["date"], "%Y-%m-%d"))
        except (KeyError, TypeError, ValueError, OverflowError):
            return float("inf")
        return (time.time() - date) / 86400

    def _call(self, term: str) -> List[Product]:
        if not self.key:
            raise FarnellError("no Farnell API key (config.ini, section [farnell])")
        wait = MIN_INTERVAL - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        params = {
            "term": term,
            "storeInfo.id": self.store,
            "resultsSettings.offset": "0",
            "resultsSettings.numberOfResults": str(self.max_results),
            "resultsSettings.responseGroup": "large",
            "callInfo.responseDataFormat": "json",
            "callInfo.apiKey": self.key,
        }
        url = f"{API_URL}?{urllib.parse.urlencode(params)}"
        try:
            with self.open_url(url, timeout=self.timeout) as answer:
                data = json.loads(answer.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise FarnellError("API key refused by Farnell (HTTP %d)" % exc.code) from None
            raise FarnellError(f"HTTP error {exc.code} from the Farnell API") from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise FarnellError(f"Farnell API unreachable ({self._hide_key(exc)})") from None
        except ValueError:
            raise FarnellError("unreadable answer from the Farnell API") from None
        finally:
            self._last_call = time.monotonic()

        if "Fault" in data:
            raise FarnellError(f"Farnell API: {self._hide_key(data['Fault'])}")
        products = []
        for answer_part in data.values():
            if isinstance(answer_part, dict):
                products.extend(Product.from_api(p) for p in answer_part.get("products") or [])
        return products

    def _hide_key(self, value) -> str:
        text = str(value)
        return text.replace(self.key, "***") if self.key else text

    def _read_cache(self) -> Dict[str, dict]:
        if not self.cache_path or not self.cache_path.exists():
            return {}
        try:
            cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
            # Entries of version 1.0 have other names ("produits"…): Farnell is asked again.
            return {k: v for k, v in cache.items() if "products" in v}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}  # damaged cache: start again from zero

    def _write_cache(self) -> None:
        if not self.cache_path:
            return
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = Path(str(self.cache_path) + ".tmp")
        temporary.write_text(json.dumps(self._cache, ensure_ascii=False, indent=1), encoding="utf-8")
        temporary.replace(self.cache_path)


# --------------------------------------------------------------------------------------
# Link with add_parts.py
# --------------------------------------------------------------------------------------


def lookup_for_adding(client: FarnellClient):
    """Search function for add_parts.PartEntry.

    Returns a dict (product found), a list of dicts (close MPNs, to choose from) or None.
    Raises FarnellError if the API is unavailable and the cache does not know the term.
    """

    def lookup(typed: str):
        if is_farnell_code(typed):
            product = client.by_code(typed)
            return product.info() if product else None
        products = client.by_mpn(typed)
        exact = exact_mpns(products, typed)
        if exact:
            return best_code(exact).info()
        # No identical MPN: one candidate per close MPN (the best code of each).
        by_mpn: Dict[str, List[Product]] = {}
        for p in products:
            by_mpn.setdefault(normalize_mpn(p.mpn), []).append(p)
        return [best_code(ps).info() for ps in by_mpn.values()][:8] or None

    return lookup


def client_from_config(config) -> FarnellClient:
    from .config import farnell_cache_path

    return FarnellClient(config.farnell_api_key, config.farnell_store, cache=farnell_cache_path())


def main(argv=None) -> int:
    import sys

    from .config import load_config

    terms = (argv if argv is not None else sys.argv[1:]) or []
    if not terms:
        print(__doc__)
        return 1
    client = client_from_config(load_config())
    for term in terms:
        try:
            if is_farnell_code(term):
                products = [p for p in [client.by_code(term)] if p]
            else:
                products = client.by_mpn(term)
        except FarnellError as exc:
            print(f"{term}: {exc}")
            continue
        print(f"{term}: {len(products)} result(s)")
        for p in products[:10]:
            print(f"  {p.summary()}")
            print(f"    type {p.type or '?'}, value {p.value or '-'}, package {p.package or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
