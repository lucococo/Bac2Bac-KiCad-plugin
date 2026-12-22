"""Ratings: voltage, tolerance, technology, power."""

import pytest

from bac2bac_kicad.matching import (
    Part,
    Ratings,
    Entry,
    Index,
    format_rating,
    normalize_technology,
    parse_power,
    parse_voltage,
    parse_tolerance,
)

C0805 = "Capacitor_SMD:C_0805_2012Metric"
R1206 = "Resistor_SMD:R_1206_3216Metric"


# --- Reading quantities ---------------------------------------------------------------


@pytest.mark.parametrize("text, expected", [
    ("50V", 50), ("50 V", 50), ("50VDC", 50), ("6V3", 6.3), ("6.3V", 6.3), ("2,5kV", 2500),
    ("500mV", 0.5), ("50", 50), ("100n/50V", 50), ("10uF 25V X5R", 25), ("", None), ("X7R", None),
])
def test_parse_voltage(text, expected):
    assert parse_voltage(text) == (pytest.approx(expected) if expected is not None else None)


def test_voltage_in_free_text():
    assert parse_voltage("TP5V", bare=False) is None  # label of a test point
    assert parse_voltage("50", bare=False) is None  # number alone: only in a dedicated field
    assert parse_voltage("100nF 16V", bare=False) == 16


@pytest.mark.parametrize("text, expected", [
    ("0.25W", 0.25), ("250mW", 0.25), ("1/4W", 0.25), ("1/8 W", 0.125), ("2W", 2), ("0.1", 0.1),
    ("10k 1% 0.125W", 0.125), ("Green", None),
])
def test_parse_power(text, expected):
    assert parse_power(text) == (pytest.approx(expected) if expected is not None else None)


@pytest.mark.parametrize("text, expected", [
    ("1%", 1), ("± 10%", 10), ("±0.1 %", 0.1), ("0,5%", 0.5), ("5", 5), ("10k 1%", 1), ("X7R", None),
])
def test_parse_tolerance(text, expected):
    assert parse_tolerance(text) == (pytest.approx(expected) if expected is not None else None)


def test_normalize_technology():
    assert normalize_technology("x7r") == "X7R"
    assert normalize_technology("NP0") == normalize_technology("C0G") == "C0G"
    assert normalize_technology("Couche épaisse") == normalize_technology("thick film") == "THICKFILM"
    assert normalize_technology("Film épais (Double Face)") == "THICKFILM"


def test_format_rating():
    assert format_rating("voltage", "50 V") == "50V"
    assert format_rating("voltage", "6V3") == "6.3V"
    assert format_rating("tolerance", "± 1 %") == "1%"
    assert format_rating("power", "1/4W") == "0.25W"
    assert format_rating("power", "250mW") == "0.25W"
    assert format_rating("technology", "np0") == "C0G"
    assert format_rating("technology", "Couche mince") == "Couche mince"
    assert format_rating("voltage", "a lot") == "a lot"


# --- Ratings of a part ----------------------------------------------------------------


def test_ratings_from_the_fields_of_the_test_project():
    c = Part("C3", "10uF", C0805, {"Voltage": "35V", "Tolerance": "20%", "Technology": "X7R"})
    assert c.ratings == Ratings(voltage=35, tolerance=20, technology="X7R")
    assert c.ratings.text() == "35V 20% X7R"


def test_power_put_in_the_technology_field():
    # Test project: the resistors have "0.25W" in the Technology field.
    c = Part("R1", "330", R1206, {"Technology": "0.25W", "Tolerance": "0.1%"})
    assert c.ratings == Ratings(tolerance=0.1, power=0.25)


def test_ratings_written_in_the_value():
    assert Part("C1", "100n/50V X7R", C0805).ratings == Ratings(voltage=50, technology="X7R")
    assert Part("R1", "10k 1% 1/4W", R1206).ratings == Ratings(tolerance=1, power=0.25)


def test_no_rating_read_in_the_value_of_a_non_passive():
    assert not Part("TP1", "TP5V", "TestPoint:TestPoint_Pad_D1.0mm").ratings


def test_empty_or_tilde_fields():
    assert not Part("C1", "100n", C0805, {"Voltage": "", "Tolerance": "~"}).ratings


# --- Matching -------------------------------------------------------------------------

STOCK = [
    Entry("B3", "C", "100n", "0805", voltage="16V", tolerance="10%", technology="X7R"),
    Entry("B4", "C", "100n", "0805", voltage="50V", tolerance="10%", technology="X7R"),
    Entry("B5", "C", "100n", "0805", voltage="50V", technology="C0G"),
    Entry("A10", "R", "330R", "1206", tolerance="5%", power="0.25W"),
    Entry("A11", "R", "330R", "1206", tolerance="0.1%", power="0.125W"),
    Entry("A12", "R", "1k", "1206"),  # without ratings
    Entry("B9", "C", "1u", "0805", mpn="GRM21BR71C105KA01L", voltage="16V"),
]


def find(ref, value, footprint, **fields):
    return Index(STOCK).find(Part(ref, value, footprint, fields))


def test_without_ratings_all_the_bins_of_the_part():
    assert find("C1", "100n", C0805).bin == "B3, B4, B5"


def test_voltage_at_least_equal():
    assert find("C1", "100n", C0805, Voltage="25V").bin == "B4, B5"
    assert find("C1", "100n", C0805, Voltage="16V").bin == "B3, B4, B5"  # exact 16V first


def test_same_technology_np0_equals_c0g():
    assert find("C1", "100n", C0805, Technology="NP0").bin == "B5"
    assert find("C1", "100n", C0805, Technology="X7R", Voltage="50V").bin == "B4"


def test_no_compatible_bin():
    r = find("C1", "100n", C0805, Voltage="100V")
    assert not r.found and r.bin == "?"
    assert any("bin B4 excluded: voltage 50V < 100V" in a for a in r.warnings)


def test_no_warning_if_a_bin_is_suitable():
    assert find("C1", "100n", C0805, Voltage="50V").warnings == []


def test_tolerance_and_power():
    assert find("R1", "330", R1206, Tolerance="1%").bin == "A11"
    assert find("R1", "330", R1206, Technology="0.25W").bin == "A10"
    r = find("R1", "330", R1206, Tolerance="1%", Technology="0.25W")
    assert not r.found
    assert any("tolerance 5% > 1%" in a for a in r.warnings)
    assert any("power 0.125W < 0.25W" in a for a in r.warnings)


def test_line_without_ratings_is_compatible_but_comes_last():
    assert find("R1", "1k", R1206, Tolerance="1%").bin == "A12"


def test_confirmed_ratings_come_first():
    stock = [
        Entry("B1", "C", "100n", "0805"),  # unknown voltage
        Entry("B2", "C", "100n", "0805", voltage="100V"),  # higher than required
        Entry("B3", "C", "100n", "0805", voltage="50V"),  # exact
    ]
    r = Index(stock).find(Part("C1", "100n", C0805, {"Voltage": "50V"}))
    assert r.bin == "B3, B2, B1"


def test_mpn_found_but_incompatible_rating_reported():
    r = find("C2", "1u", C0805, MPN="GRM21BR71C105KA01L", Voltage="50V")
    assert r.method == "mpn" and r.bin == "B9"
    assert any("voltage 16V < 50V (bin B9)" in a for a in r.warnings)


# --- Stock and entry ------------------------------------------------------------------


def test_reads_the_rating_columns_from_excel(tmp_path):
    from bac2bac_kicad.stock import load_stock

    f = tmp_path / "bacs.csv"
    f.write_bytes(
        "Bac;Type;Valeur;Boîtier;MPN;Farnell;Tension;Tolérance;Technologie;Puissance\r\n"
        "B4;C;100n;0805;;;50V;10%;X7R;\r\n".encode("cp1252")
    )
    stock = load_stock(f)
    e = stock.entries[0]
    assert (e.voltage, e.tolerance, e.technology, e.power) == ("50V", "10%", "X7R", "")
    assert stock.rating_columns() == ["voltage", "tolerance", "technology", "power"]
    stock.add(stock.new_entry("B5", "C", "0.1u", "0805", voltage="16 V", technology="np0"))
    stock.save()
    assert f.read_bytes().decode("cp1252").splitlines()[-1] == "B5;C;100n;0805;;;16V;;C0G;"


def test_rating_without_a_column_refused(tmp_path):
    from bac2bac_kicad.stock import load_stock

    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\n", encoding="utf-8")
    stock = load_stock(f)
    assert stock.rating_columns() == []
    stock.add(stock.new_entry("B5", "C", "100n", "0805", voltage="16V"))
    with pytest.raises(ValueError, match="tension"):
        stock.save()


def test_unknown_rating(tmp_path):
    from bac2bac_kicad.stock import load_stock

    with pytest.raises(TypeError):
        load_stock(tmp_path / "x.csv").new_entry("B5", "C", "100n", "0805", color="rouge")


def test_adding_asks_the_ratings(tmp_path):
    from bac2bac_kicad.add_parts import PartEntry
    from bac2bac_kicad.stock import load_stock

    f = tmp_path / "bacs.csv"
    f.write_text(
        "bac,type,valeur,boitier,mpn,farnell,tension,tolerance,technologie,puissance\n"
        "B1,C,10n,0805,,,,,,\n",
        encoding="utf-8",
    )
    # MPN, type, value, package, voltage, tolerance, technology, Farnell, bin, end.
    answers = iter(["CL21B104KBCNNNC", "C", "100n", "0805", "50 V", "±10%", "x7r", "", "", ""])
    write = []
    PartEntry(f, read=lambda q: next(answers), write=write.append).run()
    e = load_stock(f).entries[-1]
    assert (e.bin, e.voltage, e.tolerance, e.technology, e.power) == ("B2", "50V", "10%", "X7R", "")
    assert "B2 | C 100n 0805 50V 10% X7R MPN CL21B104KBCNNNC" in "\n".join(write)


def test_adding_reports_missing_columns(tmp_path):
    from bac2bac_kicad.add_parts import PartEntry

    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\n", encoding="utf-8")
    answers = iter(["CL21B104KBCNNNC", "C", "100n", "0805", "", "", ""])
    write = []
    PartEntry(f, read=lambda q: next(answers), write=write.append).run()
    assert any("has no column tension, tolerance, technologie" in s for s in write)


# --- Farnell --------------------------------------------------------------------------


def test_farnell_product_checked_against_the_bom():
    from types import SimpleNamespace

    from bac2bac_kicad.bom_export import group_parts, product_mismatches
    from bac2bac_kicad.farnell_api import Product

    p = Product(
        sku="1828921", mpn="C0603C104K3RACTU", description="KEMET - C0603C104K3RACTU - Condensateur",
        attributes={"Capacité": "0.1 µF", "Tension (DC)": "25 V", "Tolérance de capacité": "± 10%",
                   "Diélectrique": "X7R", "Boîtier de condensateur": "0603 [Métrique 1608]"},
    )
    assert p.rating_texts == {"voltage": "25V", "tolerance": "10%", "technology": "X7R"}
    assert p.info()["voltage"] == "25V"

    c0603 = "Capacitor_SMD:C_0603_1608Metric"
    (line,) = group_parts(Index([]).find_all([Part("C1", "100n", c0603, {"Voltage": "50V"})]))
    assert product_mismatches(line, p) == ["voltage 25V < 50V"]
    (line,) = group_parts(Index([]).find_all([Part("C1", "100n", c0603, {"Voltage": "16V"})]))
    assert product_mismatches(line, p) == []
    # Product without ratings (SimpleNamespace, as in other tests): not checked.
    assert product_mismatches(line, SimpleNamespace(sku="1", type="C", value="100n", package="0603")) == []
