"""Matching rules shared with the Bac2Bac app.

matching_cases.json is the same file as test/matching_cases.json in the app.
"""

import json
from pathlib import Path

import pytest

from bac2bac_kicad.stock import FRENCH_COLUMNS, format_value
from bac2bac_kicad.matching import Part, Entry, Index, normalize_package, parse_value

CASES = json.loads((Path(__file__).parent / "matching_cases.json").read_text(encoding="utf-8"))
ENGLISH = {french: name for name, french in FRENCH_COLUMNS.items()}
METHODS = {"mpn": {"mpn"}, "farnell": {"farnell"}, "value": {"type_value_package", "type_value"}, None: {""}}


@pytest.mark.parametrize("text, type_, number, written", CASES["values"])
def test_value(text, type_, number, written):
    v = parse_value(text)
    assert v is None if number is None else v == pytest.approx(number)
    assert format_value(text, type_) == written


@pytest.mark.parametrize("footprint, package", CASES["packages"])
def test_package(footprint, package):
    assert normalize_package(footprint) == package


@pytest.mark.parametrize("case", CASES["parts"], ids=lambda c: c["name"])
def test_part(case):
    fields = {"MPN": case.get("mpn", ""), "Farnell": case.get("farnell", "")}
    r = Index((Entry(**{ENGLISH.get(k, k): v for k, v in e.items()}) for e in CASES["stock"]), CASES["outsideTypes"]).find(
        Part(case["ref"], case["value"], case["footprint"], fields)
    )
    assert [e.bin for e in r.candidates] == case["bins"], r.warnings
    if case.get("outside"):
        assert (r.method, r.bin) == ("outside", "CARTE")
    else:
        assert r.method in METHODS[case["via"]]
