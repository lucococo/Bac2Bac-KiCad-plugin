import codecs

import pytest

from bac2bac_kicad.stock import StockModified, load_stock, format_value
from bac2bac_kicad.matching import parse_value


@pytest.mark.parametrize(
    "text, type_, expected",
    [
        ("4.7k", "R", "4k7"),
        ("4K7", "R", "4k7"),
        ("4700", "R", "4k7"),
        ("49.9", "R", "49R9"),
        ("100", "R", "100R"),
        ("0", "R", "0R"),
        ("0.47", "R", "0R47"),
        ("12.4k", "R", "12k4"),
        ("1Meg", "R", "1M"),
        ("2.2M", "R", "2M2"),
        ("0.1uF", "C", "100n"),
        ("100 nF", "C", "100n"),
        ("4.7µF", "C", "4u7"),
        ("22pF", "C", "22p"),
        ("1000p", "C", "1n"),
        ("10uH", "L", "10u"),
        ("TSX3225-25MHz", "Y", "TSX3225-25MHz"),
        ("FerriteBead_Small", "FB", "FerriteBead_Small"),
        ("  Green ", "D", "Green"),
    ],
)
def test_format_value(text, type_, expected):
    assert format_value(text, type_) == expected


@pytest.mark.parametrize("text", ["4k7", "49.9", "0.47", "100n", "4.7u", "22p", "1M", "12k4", "6.8n"])
@pytest.mark.parametrize("type_", ["R", "C", "L"])
def test_format_value_keeps_the_value(text, type_):
    assert parse_value(format_value(text, type_)) == pytest.approx(parse_value(text))


# --- Writing ---------------------------------------------------------------------------


def test_adding_keeps_the_excel_file(tmp_path):
    # French Excel: ";", cp1252, CRLF, column added by hand, comment, accents.
    original = (
        "bac;type;valeur;boîtier;mpn;farnell;quantité\r\n"
        "A1;R;10k;0805;;;une centaine\r\n"
        "# drawer B: capacitors;;;;;;\r\n"
        "B1;C;100n;0805;;;\r\n"
    ).encode("cp1252")
    f = tmp_path / "bacs.csv"
    f.write_bytes(original)

    stock = load_stock(f)
    stock.add(stock.new_entry("a2", "r", "4.7k", "Resistor_SMD:R_0805_2012Metric"))
    bak = stock.save()

    content = f.read_bytes()
    assert content.startswith(original)  # nothing changed before
    assert content[len(original):] == b"A2;R;4k7;0805;;;\r\n"
    assert bak.read_bytes() == original
    assert [e.bin for e in load_stock(f).entries] == ["A1", "B1", "A2"]


def test_adding_does_not_repeat_the_bom_mark(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_bytes(codecs.BOM_UTF8 + "bac,type,valeur,boitier,mpn,farnell\n".encode())
    stock = load_stock(f)
    stock.add(stock.new_entry("D1", "D", "Green", "1206", "VFJD1105W-5C63A-TR"))
    stock.save()
    content = f.read_bytes()
    assert content.count(codecs.BOM_UTF8) == 1
    assert content.endswith(b"D1,D,Green,1206,VFJD1105W-5C63A-TR,\n")


def test_file_without_a_final_newline(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,10k,0805,,", encoding="utf-8")
    stock = load_stock(f)
    stock.add(stock.new_entry("A2", "R", "22k", "0805"))
    stock.save()
    assert f.read_text(encoding="utf-8").splitlines()[-2:] == ["A1,R,10k,0805,,", "A2,R,22k,0805,,"]


def test_missing_file_created_with_its_header(tmp_path):
    f = tmp_path / "bacs.csv"
    stock = load_stock(f)
    stock.add(stock.new_entry("A1", "R", "10k", "0805"))
    assert stock.save() is None  # no .bak: nothing to back up
    assert f.read_text(encoding="utf-8") == (
        "bac,type,valeur,boitier,mpn,farnell,tension,tolerance,technologie,puissance\n"
        "A1,R,10k,0805,,,,,,\n"
    )


def test_file_modified_in_the_meantime(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\n", encoding="utf-8")
    stock = load_stock(f)
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,10k,0805,,\n", encoding="utf-8")
    stock.add(stock.new_entry("A1", "R", "22k", "0805"))
    with pytest.raises(StockModified):
        stock.save()


def test_missing_column_refused(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier\n", encoding="utf-8")
    stock = load_stock(f)
    stock.add(stock.new_entry("A1", "R", "22k", "0805", farnell="123456"))
    with pytest.raises(ValueError, match="mpn, farnell"):
        stock.save()


# --- Safeguards and free bins ----------------------------------------------------------


@pytest.fixture
def stock(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text(
        "bac,type,valeur,boitier,mpn,farnell\n"
        "A1,R,1k,0805,,\n"
        "A3,R,10k,0805,,\n"
        "A4,R,100k,0805,,\n"
        "B1,C,100n,0805,GRM21BR71H104KA01L,1414664\n"
        "C1,U,,SOT-23-5,74LVC1G17,\n"
        "CARTE,J,SMA,SMA_AMPHENOL,,\n",
        encoding="utf-8",
    )
    return load_stock(f, bins_per_drawer=5)


def test_duplicate_by_mpn_or_farnell(stock):
    assert stock.duplicate(mpn="grm21br71h104ka01l").bin == "B1"
    assert stock.duplicate(farnell="1414664").bin == "B1"
    assert stock.duplicate(mpn="UNKNOWN", farnell="") is None


def test_same_part(stock):
    assert [e.bin for e in stock.same_part("C", "0.1u", "Capacitor_SMD:C_0805_2012Metric")] == ["B1"]
    assert stock.same_part("C", "100n", "0603") == []


def test_free_bin_next_to_close_values(stock):
    assert stock.suggest_bin("R", "4k7") == "A2"  # between 1k (A1) and 10k (A3)
    assert stock.suggest_bin("R", "1M") == "A5"  # after 100k (A4)
    assert stock.suggest_bin("R", "10R") == "A2"  # before 1k: closest free bin


def test_type_without_a_drawer_gets_the_first_empty_one(stock):
    assert stock.suggest_bin("Q", "") == "D1"  # A, B, C are used; CARTE is ignored


def test_full_drawer(stock):
    for n in (2, 5):
        stock.add(stock.new_entry(f"A{n}", "R", f"{n}k", "0805"))
    assert stock.free_bins("A") == []
    assert stock.suggest_bin("R", "4k7") == "D1"


def test_occupants(stock):
    assert [e.value for e in stock.occupants("a3")] == ["10k"]
    assert stock.occupants("A2") == []
