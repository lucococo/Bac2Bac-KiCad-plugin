from bac2bac_kicad.bom_export import group_parts
from bac2bac_kicad.matching import Part, Entry, Index

STOCK = [
    Entry("B17", "C", "100n", "0805", "", "1414664"),
    Entry("A23", "R", "10k", "0805", "", ""),
    Entry("A5", "R", "33R", "0805", "", ""),
    Entry("CARTE", "J", "SMA", "SMA_AMPHENOL", "", ""),
    Entry("A9", "R", "50R", "1206", "FC1206K50R0FST0", ""),
]
R0805 = "Resistor_SMD:R_0805_2012Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"


def lines(parts):
    return group_parts(Index(STOCK).find_all(parts))


def test_groups_equal_values_and_sorts_the_refs():
    ls = lines([Part("C10", "100nF", C0805), Part("C2", "0.1u", C0805), Part("C1", "100n", C0805)])
    assert len(ls) == 1
    l = ls[0]
    assert (l.refs, l.quantity, l.bin, l.farnell, l.farnell_source) == (["C1", "C2", "C10"], 3, "B17", "1414664", "stock")


def test_order_cabinet_then_outside_then_not_found_then_dnp():
    ls = lines([
        Part("C1", "DNP", C0805),
        Part("R9", "22k", R0805),
        Part("J1", "SMA", "Connector_Coaxial:SMA_Amphenol_132134-11_Vertical"),
        Part("R1", "10k", R0805),
        Part("C2", "100n", C0805),
        Part("R2", "33R", R0805),
    ])
    assert [l.bin for l in ls] == ["A5", "A23", "B17", "CARTE", "?", "DNP"]


def test_warnings_are_grouped_by_message():
    fields = {"Ref_manufacturer": "FC1206K50R0FST0"}
    ls = lines([Part(f"R{i}", "50", R0805, dict(fields)) for i in (28, 4, 29)])
    assert len(ls) == 1
    assert ls[0].warning_texts() == ["R4, R28, R29: MPN FC1206K50R0FST0: package 0805 ≠ 1206 (bin A9)"]


def test_farnell_code_of_the_symbol_splits_the_lines():
    ls = lines([Part("C1", "100n", C0805), Part("C2", "100n", C0805, {"Farnell": "9999999"})])
    assert sorted((l.refs_text, l.farnell, l.farnell_source) for l in ls) == [
        ("C1", "1414664", "stock"),
        ("C2", "9999999", "symbol"),
    ]


def test_mpn_to_copy_and_search_term():
    ls = lines([
        Part("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        Part("R7", "22k", R0805),
        Part("C2", "100n", C0805),
        Part("R4", "50", R0805, {"Ref_manufacturer": "FC1206K50R0FST0"}),
    ])
    by_ref = {l.refs[0]: l for l in ls}
    assert (by_ref["U1"].mpn_or_value, by_ref["U1"].search_term) == ("W5500", "W5500")
    assert (by_ref["R7"].mpn_or_value, by_ref["R7"].search_term) == ("", "résistance 22k 0805")
    assert by_ref["C2"].search_term == "1414664"  # known Farnell code
    assert by_ref["R4"].mpn_or_value == "FC1206K50R0FST0"
    assert by_ref["C2"].line_text() == "B17\t1\tC2\t100n\t0805\t\t\t1414664"


def test_search_url():
    from bac2bac_kicad.farnell_api import search_url

    assert search_url("résistance 22k 0805") == "https://fr.farnell.com/search?st=r%C3%A9sistance%2022k%200805"
    assert search_url("RC0805FR-0710KL") == "https://fr.farnell.com/search?st=RC0805FR-0710KL"


# --- Missing Farnell codes, exports ------------------------------------------------------

from types import SimpleNamespace as Product

from bac2bac_kicad.bom_export import (
    fill_farnell,
    write_farnell_bom,
    write_extra_data,
    lines_without_code,
    check_farnell,
)


def test_fill_farnell_and_check_the_product():
    ls = lines([
        Part("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        Part("D1", "MRBS140", "Diode_SMD:D_SMC", {"Ref_manfacturer": "MBRS540T3G"}),
        Part("C5", "47p", C0805, {"Ref_manufacturer": "C1206C104J5RACTU"}),  # MPN of a 100n
        Part("C7", "10uF", C0805, {"Ref_manufacturer": "C3216X7R1V106M160AC"}),  # MPN of a 1206
        Part("R7", "22k", R0805),  # no MPN: nothing to search
    ])
    catalog = {
        "MBRS540T3G": Product(sku="2101838", type="D", value="", package="SMC"),
        "C1206C104J5RACTU": Product(sku="1650885", type="C", value="0.1µF", package="1206"),
        "C3216X7R1V106M160AC": Product(sku="2525181", type="C", value="10µF", package="1206"),
    }
    searched = []

    def find(mpn):
        searched.append(mpn)
        return catalog.get(mpn)

    messages = fill_farnell(ls, find)
    by_ref = {l.refs[0]: l for l in ls}
    assert (by_ref["D1"].farnell, by_ref["D1"].farnell_source) == ("2101838", "api")
    assert by_ref["C5"].farnell == "" and "value 0.1µF ≠ 47p" in " ".join(by_ref["C5"].warnings)
    assert by_ref["C7"].farnell == "" and "package 1206 ≠ 0805" in " ".join(by_ref["C7"].warnings)
    assert "R7" not in " ".join(searched)
    assert messages[0] == "1 Farnell code(s) found with the API."
    assert [l.refs[0] for l in lines_without_code(ls)] == ["C5", "C7", "R7", "U1"]


def test_fill_farnell_api_unavailable():
    ls = lines([Part("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm")])

    def broken(mpn):
        raise RuntimeError("Farnell API unreachable")

    assert fill_farnell(ls, broken) == ["Farnell search interrupted: Farnell API unreachable"]


def test_test_points_grouped_by_mpn():
    tp = "Lucas_Local:TestPoint-loop-D1mm"
    ls = lines([Part(f"TP{i}", v, tp, {"Ref_manufacturer": "262-2220"})
                 for i, v in [(3, "TP24V"), (7, "TP5V"), (28, "TPAD1")]])
    assert len(ls) == 1
    assert (ls[0].quantity, ls[0].value) == (3, "TP24V, TP5V, TPAD1")


def test_farnell_bom_csv(tmp_path):
    ls = lines([Part("C1", "100n", C0805), Part("C2", "100n", C0805),
                 Part("R7", "22k", R0805), Part("C9", "DNP", C0805)])
    f = tmp_path / "bom.csv"
    assert write_farnell_bom(f, ls, board_count=5) == 2
    content = f.read_text(encoding="utf-8-sig").splitlines()
    assert content[0].startswith("Farnell code,Quantity,Qty per board")
    assert content[1] == '1414664,10,2,"C1, C2",100n,0805,,Capacitor_SMD:C_0805_2012Metric,,B17'
    assert content[2].startswith(",5,1,R7,22k")  # without a code: kept, last


def test_ibom_extra_data(tmp_path):
    from bac2bac_kicad.run_ibom import ibom_command  # noqa: F401  (imported without KiCad)

    ls = lines([Part("C1", "100n", C0805, {"Ref_manufacturer": "GRM"}),
                 Part("C9", "DNP", C0805)])
    f = tmp_path / "extra.xml"
    write_extra_data(f, ls, {"C1": {"Reference": "C1", "Value": "100n", "Ref_manufacturer": "GRM"}, "C9": {}})

    # Read back with the same parser as iBom (xml.dom.minidom).
    from xml.dom import minidom

    fields = {}
    for comp in minidom.parse(str(f)).getElementsByTagName("comp"):
        fields[comp.attributes["ref"].value] = {
            fld.attributes["name"].value: "".join(n.data for n in fld.childNodes) for fld in comp.getElementsByTagName("field")
        }
    assert fields["C1"] == {"Ref_manufacturer": "GRM", "Bin": "B17", "Farnell": "1414664", "MPN": "GRM"}
    assert fields["C9"]["kicad_dnp"] == "DNP" and fields["C9"]["Bin"] == "DNP"


def test_ibom_command():
    from pathlib import Path

    from bac2bac_kicad.run_ibom import ibom_command

    cmd = ibom_command(Path("py.exe"), Path("gen.py"), Path("board.kicad_pcb"), Path("x.xml"), Path("bom"), "board_ibom")
    assert cmd[:3] == ["py.exe", "gen.py", "board.kicad_pcb"]
    assert "--use-ini" in cmd and "--no-browser" in cmd
    assert cmd[cmd.index("--show-fields") + 1] == "Value,Footprint,Bin,Farnell,MPN"
    assert cmd[cmd.index("--dnp-field") + 1] == "kicad_dnp"
    assert cmd[cmd.index("--name-format") + 1] == "board_ibom"


def test_check_farnell_keeps_valid_codes_and_replaces_outdated_ones():
    ls = lines([
        Part("C1", "100n", C0805),  # 1414664 from bacs.csv: valid
        Part("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm", {"supplier_ref": "2101838"}),  # valid
        Part("U2", "LM358", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                  {"Supplier_Ref": "1111111", "MPN": "LM358DR"}),  # no longer manufactured
        Part("R9", "50R", "Resistor_SMD:R_1206_3216Metric",
                  {"Ref_supplier": "71-FC1206K50R0FST0"}),  # Mouser code: unknown at Farnell
    ])
    codes = {
        "1414664": Product(sku="1414664", status="STOCKED", available=True),
        "2101838": Product(sku="2101838", status="DIRECT_SHIP", available=True),
        "1111111": Product(sku="1111111", status="NO_LONGER_MANUFACTURED", available=False),
    }
    checked = []

    def check(code):
        checked.append(code)
        return codes.get(code)

    messages = check_farnell(ls, check)
    by_ref = {l.refs[0]: l for l in ls}
    assert (by_ref["C1"].farnell, by_ref["U1"].farnell) == ("1414664", "2101838")
    assert by_ref["U2"].farnell == "" and "NO_LONGER_MANUFACTURED" in " ".join(by_ref["U2"].warnings)
    assert by_ref["R9"].farnell == "" and "not found" in " ".join(by_ref["R9"].warnings)
    assert messages == ["4 existing Farnell code(s) checked, 2 outdated."]

    # Only the outdated codes are searched by MPN; an outdated replacement is not used.
    searched = []

    def find(mpn):
        searched.append(mpn)
        return {
            "LM358DR": Product(sku="2294599", type="U", value="", package="SOIC-8", available=True),
            "FC1206K50R0FST0": Product(sku="3333333", type="R", value="50ohm", package="1206",
                                       status="NO_LONGER_STOCKED", available=False),
        }.get(mpn)

    fill_farnell(ls, find)
    assert "W5500" not in searched
    assert (by_ref["U2"].farnell, by_ref["U2"].farnell_source) == ("2294599", "api")
    assert by_ref["R9"].farnell == ""


def test_check_farnell_api_unavailable_keeps_the_codes():
    ls = lines([Part("C1", "100n", C0805)])

    def broken(code):
        raise RuntimeError("Farnell API unreachable")

    assert check_farnell(ls, broken) == ["Check of the Farnell codes interrupted: Farnell API unreachable"]
    assert ls[0].farnell == "1414664"
