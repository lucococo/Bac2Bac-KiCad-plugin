from servante_ibom.matching import Composant
from servante_ibom.inventaire import charger


def test_csv_virgule_utf8(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text(
        "bac,type,valeur,boitier,mpn,farnell\n"
        "A17,C,100n,0603,GRM188R71H104KA93D,1828921\n"
        "\n"
        "B12,U,,LQFP-48,STM32G431CBT6,3369460\n",
        encoding="utf-8",
    )
    inv = charger(f)
    assert inv.delimiteur == ","
    assert [e.bac for e in inv.entrees] == ["A17", "B12"]
    assert inv.entrees[1].ligne == 4


def test_csv_excel_francais(tmp_path):
    # Excel FR : séparateur « ; », cp1252, en-tête accentué, virgule décimale.
    f = tmp_path / "bacs.csv"
    f.write_bytes(
        "Bac;Type;Valeur;Boîtier;MPN;Farnell\r\n"
        "a3;R;4,7k;0603;;2059305\r\n"
        "# commentaire;;;;;\r\n".encode("cp1252")
    )
    inv = charger(f)
    assert inv.delimiteur == ";"
    assert inv.encodage == "cp1252"
    assert len(inv.entrees) == 1
    e = inv.entrees[0]
    assert (e.bac, e.boitier, e.farnell) == ("A3", "0603", "2059305")

    r = inv.index().chercher(Composant("R1", "4k7", "Resistor_SMD:R_0603_1608Metric"))
    assert r.bac == "A3"


def test_bacs_servante_et_speciaux():
    from servante_ibom.inventaire import est_bac_servante

    assert est_bac_servante("A17") and est_bac_servante("b3")
    assert not est_bac_servante("CARTE")
    assert not est_bac_servante("ARMOIRE")
