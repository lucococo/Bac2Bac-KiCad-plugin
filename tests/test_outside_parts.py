"""Test points excluded everywhere, connectors outside the cabinet (always in BOARD)."""

from pathlib import Path

from bac2bac_kicad.bom_export import group_parts
from bac2bac_kicad.config import Config, load_config
from bac2bac_kicad.generate import analyze
from bac2bac_kicad.run_ibom import ibom_command
from bac2bac_kicad.matching import Part, Entry, Index

C0805 = "Capacitor_SMD:C_0805_2012Metric"
SMA = "Connector_Coaxial:SMA_Amphenol_132134-11_Vertical"
STOCK = [
    Entry("B17", "C", "100n", "0805"),
    Entry("A3", "J", "", "", "897-1262", "3049480"),  # connector put in a bin by mistake
    Entry("BOARD", "JP", "Jumper_2_Open", "PINHEADER_1X02"),
]


def test_connector_not_in_stock_is_outside_the_cabinet():
    r = Index(STOCK, outside_types=["J"]).find(Part("J1", "SMA", SMA))
    assert r.found and r.bin == "BOARD" and r.method == "outside"


def test_connector_keeps_its_farnell_code_but_never_a_cabinet_bin():
    r = Index(STOCK, outside_types=["J"]).find(
        Part("J2", "Conn_01x02", "x:y", {"MPN": "897-1262"})
    )
    assert r.bin == "BOARD" and r.farnell == "3049480"


def test_without_outside_types_connectors_are_ordinary_parts():
    assert not Index(STOCK).find(Part("J1", "SMA", SMA)).found


def test_jp_jumpers_are_not_j():
    r = Index(STOCK, outside_types=["J"]).find(Part("JP1", "Jumper_2_Open", "x:PinHeader_1x02"))
    assert r.method != "outside"


def test_dnp_connector_stays_dnp():
    r = Index(STOCK, outside_types=["J"]).find(Part("J3", "SMA", SMA, dnp=True))
    assert r.bin == "DNP"


def test_outside_bom_line_sorted_with_board():
    ls = group_parts(Index(STOCK, ["J"]).find_all(
        [Part("J1", "SMA", SMA), Part("C1", "100n", C0805), Part("X1", "?", "x:y")]
    ))
    assert [(l.bin, l.found) for l in ls] == [("B17", True), ("BOARD", True), ("?", False)]


def test_analyze_excludes_test_points(tmp_path):
    csv = tmp_path / "bacs.csv"
    csv.write_text("bac,type,valeur,boitier,mpn,farnell\nB17,C,100n,0805,,\n", encoding="utf-8")
    config = Config(stock_path=csv)
    parts = [
        Part("C1", "100n", C0805),
        Part("TP1", "TP5V", "TestPoint:TestPoint_Pad_D1.0mm"),
        Part("TP12", "GND", "TestPoint:TestPoint_Pad_D1.0mm"),
        Part("J1", "SMA", SMA),
    ]
    a = analyze(parts, config)
    assert [c.ref for c in a.excluded] == ["TP1", "TP12"]
    assert [c.ref for c in a.parts] == ["C1", "J1"]
    assert {r for l in a.lines for r in l.refs} == {"C1", "J1"}
    assert {l.refs_text: l.bin for l in a.lines} == {"C1": "B17", "J1": "CARTE"}


def test_config_part_prefixes(tmp_path):
    ini = tmp_path / "config.ini"
    ini.write_text("[composants]\nexclus = TP, MH*\nhors_servante = j;P\n", encoding="utf-8")
    c = load_config(ini)
    assert c.excluded_prefixes == ("TP", "MH") and c.outside_prefixes == ("J", "P")

    ini.write_text("[inventaire]\nchemin = bacs.csv\n", encoding="utf-8")
    c = load_config(ini)
    assert c.excluded_prefixes == ("TP",) and c.outside_prefixes == ("J",)  # default values

    ini.write_text("[composants]\nexclus =\nhors_servante =\n", encoding="utf-8")
    c = load_config(ini)
    assert c.excluded_prefixes == () and c.outside_prefixes == ()  # turned off


def _command(tmp_path, prefixes):
    return ibom_command(
        Path("py.exe"), tmp_path / "ibom" / "gen.py", tmp_path / "board" / "board.kicad_pcb",
        Path("x.xml"), Path("bom"), "board_ibom", prefixes,
    )


def test_ibom_blacklist_merged_with_the_users(tmp_path):
    (tmp_path / "ibom").mkdir()
    (tmp_path / "board").mkdir()
    (tmp_path / "ibom" / "config.ini").write_text(
        "[general]\ncomponent_blacklist=H*\n", encoding="utf-8"
    )
    cmd = _command(tmp_path, ("TP",))
    assert cmd[cmd.index("--blacklist") + 1] == "H*,TP*"  # global config.ini of iBom

    (tmp_path / "board" / "ibom.config.ini").write_text(
        "[html_defaults]\nbom_name_format=%p-%r\n[general]\ncomponent_blacklist=MH*,LOGO1,TP*\n",
        encoding="utf-8",
    )
    cmd = _command(tmp_path, ("TP",))
    assert cmd[cmd.index("--blacklist") + 1] == "MH*,LOGO1,TP*"  # ini of the project first


def test_blacklist_without_ini_or_prefix(tmp_path):
    cmd = _command(tmp_path, ("TP",))
    assert cmd[cmd.index("--blacklist") + 1] == "TP*"
    assert "--blacklist" not in _command(tmp_path, ())  # the user's list is left alone


def test_adding_suggests_carte_for_a_connector(tmp_path):
    from bac2bac_kicad.add_parts import PartEntry
    from bac2bac_kicad.stock import load_stock

    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,1k,0805,,\n", encoding="utf-8")
    answers = iter(["1462645", "J", "SMA", "SMA_AMPHENOL", "", "", ""])  # last "": Bin = CARTE
    PartEntry(f, read=lambda q: next(answers), write=lambda s: None).run()
    assert load_stock(f).entries[-1].bin == "CARTE"
