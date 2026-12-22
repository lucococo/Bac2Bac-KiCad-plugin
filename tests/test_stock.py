import pytest

from bac2bac_kicad.matching import Entry, Part
from bac2bac_kicad.stock import load_stock


def test_csv_comma_utf8(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text(
        "bac,type,valeur,boitier,mpn,farnell\n"
        "A17,C,100n,0603,GRM188R71H104KA93D,1828921\n"
        "\n"
        "B12,U,,LQFP-48,STM32G431CBT6,3369460\n",
        encoding="utf-8",
    )
    stock = load_stock(f)
    assert stock.delimiter == ","
    assert [e.bin for e in stock.entries] == ["A17", "B12"]
    assert stock.entries[1].line == 4


def test_csv_from_french_excel(tmp_path):
    # French Excel: ";" separator, cp1252, header with accents, decimal comma.
    f = tmp_path / "bacs.csv"
    f.write_bytes(
        "Bac;Type;Valeur;Boîtier;MPN;Farnell\r\n"
        "a3;R;4,7k;0603;;2059305\r\n"
        "# commentaire;;;;;\r\n".encode("cp1252")
    )
    stock = load_stock(f)
    assert stock.delimiter == ";"
    assert stock.encoding == "cp1252"
    assert len(stock.entries) == 1
    e = stock.entries[0]
    assert (e.bin, e.package, e.farnell) == ("A3", "0603", "2059305")

    r = stock.index().find(Part("R1", "4k7", "Resistor_SMD:R_0603_1608Metric"))
    assert r.bin == "A3"


def test_english_column_names(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("Bin,Type,Value,Package,MPN,Farnell,Voltage\nA1,C,100n,0603,,,16V\n", encoding="utf-8")
    stock = load_stock(f)
    assert stock.entries == [Entry("A1", "C", "100n", "0603", line=2, voltage="16V")]
    stock.add(stock.new_entry("A2", "C", "1u", "0603", voltage="50 V"))
    stock.save()
    assert f.read_text(encoding="utf-8").endswith("\nA2,C,1u,0603,,,50V\n")

    stock.add(stock.new_entry("A3", "R", "1k", "0603", power="1/4W"))
    with pytest.raises(ValueError, match="column.s. power"):  # named as in the file
        stock.save()


def test_place_outside_the_cabinet_follows_the_language_of_the_file(tmp_path):
    for header, label in (("bin,type,value", "BOARD"), ("bac,type,valeur", "CARTE")):
        f = tmp_path / "bacs.csv"
        f.write_text(f"{header}\nA1,R,10k\n", encoding="utf-8")
        assert load_stock(f).outside_label == label
        assert load_stock(f).index(["J"]).find(Part("J1", "SMA", "x:y")).bin == label
    assert load_stock(tmp_path / "new.csv").outside_label == "BOARD"


def test_french_file_with_an_english_column_of_its_own(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell,value\nA1,C,100n,0603,,,2 EUR\n", encoding="utf-8")
    stock = load_stock(f)
    assert stock.entries[0].value == "100n"
    stock.add(stock.new_entry("A2", "C", "1u", "0603"))
    stock.save()
    assert f.read_text(encoding="utf-8").endswith("\nA2,C,1u,0603,,,\n")


def test_cabinet_bins_and_special_places():
    from bac2bac_kicad.stock import is_cabinet_bin

    assert is_cabinet_bin("A17") and is_cabinet_bin("b3")
    assert not is_cabinet_bin("CARTE")
    assert not is_cabinet_bin("ARMOIRE")
