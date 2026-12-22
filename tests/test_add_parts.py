import pytest

from bac2bac_kicad.add_parts import PartEntry
from bac2bac_kicad.stock import load_stock

HEADER = "bac,type,valeur,boitier,mpn,farnell\n"


@pytest.fixture
def csv(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text(
        HEADER
        + "A1,R,1k,0805,,\n"
        + "A2,R,10k,0805,,\n"
        + "B1,C,100n,0805,GRM21BR71H104KA01L,1414664\n",
        encoding="utf-8",
    )
    return f


def run_entry(path, answers):
    """Runs the entry loop with scripted answers; returns the output."""
    answers = iter(answers)
    write = []

    def read(prompt):
        write.append(prompt)
        try:
            return next(answers)
        except StopIteration:
            raise EOFError

    PartEntry(path, bins_per_drawer=42, read=read, write=write.append).run()
    return "\n".join(write)


def test_adding_a_resistor_in_the_suggested_bin(csv):
    write = run_entry(csv, ["RC0805FR-074K7L", "R", "4.7k", "Resistor_SMD:R_0805_2012Metric", "", "", "", ""])
    assert "-> 4k7" in write and "-> 0805" in write
    e = load_stock(csv).entries[-1]
    assert (e.bin, e.type, e.value, e.package, e.mpn) == ("A3", "R", "4k7", "0805", "RC0805FR-074K7L")
    assert (csv.parent / "bacs.csv.bak").exists()


def test_farnell_code_detected(csv):
    run_entry(csv, ["2447230", "R", "22k", "0805", "", "", ""])
    e = load_stock(csv).entries[-1]
    assert (e.farnell, e.mpn, e.value) == ("2447230", "", "22k")


def test_duplicate_gives_the_existing_bin(csv):
    write = run_entry(csv, ["1414664", ""])
    assert "Already in stock: bin B1" in write
    assert len(load_stock(csv).entries) == 3


def test_duplicate_mpn_typed_later(csv):
    write = run_entry(csv, ["9999999", "C", "100n", "0805", "grm21br71h104ka01l", ""])
    assert "Already in stock: bin B1" in write
    assert len(load_stock(csv).entries) == 3


def test_used_bin_refused_then_another_bin(csv):
    # MPN, type, value, package, farnell, bin A1 (used), sharing refused, bin A5.
    write = run_entry(csv, ["MPN-X", "R", "2k2", "0805", "", "A1", "n", "A5", ""])
    assert "Bin A1 is already used" in write
    assert load_stock(csv).entries[-1].bin == "A5"


def test_used_bin_shared(csv):
    run_entry(csv, ["MPN-Y", "R", "2k2", "0805", "", "A1", "y", ""])
    assert [e.value for e in load_stock(csv).occupants("A1")] == ["1k", "2k2"]


def test_identical_part_cancelled(csv):
    write = run_entry(csv, ["MPN-Z", "R", "10000", "0805", "", "n", ""])
    assert "Identical part" in write and "A2" in write
    assert len(load_stock(csv).entries) == 3


def test_unreadable_value_asked_again(csv):
    run_entry(csv, ["MPN-W", "C", "hundred nano", "n", "100p", "0805", "", "", ""])
    assert load_stock(csv).entries[-1].value == "100p"


def test_type_required(csv):
    write = run_entry(csv, ["MPN-V", "", "123", "U", "", "SOIC-8", "", "", ""])
    assert "The type is required" in write
    e = load_stock(csv).entries[-1]
    assert (e.type, e.package, e.bin) == ("U", "SOIC-8", "C1")  # new type -> empty drawer


def test_place_outside_the_cabinet_shared_without_a_question(csv):
    run_entry(csv, ["MPN-A", "J", "SMA", "SMA_Amphenol", "", "carte", ""])
    run_entry(csv, ["MPN-B", "J", "RJ45", "RJ45", "", "CARTE", ""])
    assert len(load_stock(csv).occupants("CARTE")) == 2


def test_locked_file(csv, monkeypatch):
    from bac2bac_kicad import stock

    def refuse(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(stock.os, "replace", refuse)
    write = run_entry(csv, ["MPN-L", "R", "47k", "0805", "", "", ""])
    assert "open in Excel" in write
    assert len(load_stock(csv).entries) == 3


def test_lookup_gives_the_default_answers(csv):
    # Stands for the Farnell API.
    def lookup(typed):
        return {"mpn": "GRM188", "type": "C", "value": "1u", "package": "0603", "description": "MLCC 1uF"}

    answers = iter(["3019637", "", "", "", "", ""])
    write = []
    PartEntry(csv, read=lambda q: next(answers, ""), write=write.append, lookup=lookup).run()
    e = load_stock(csv).entries[-1]
    assert (e.type, e.value, e.package, e.mpn, e.farnell) == ("C", "1u", "0603", "GRM188", "3019637")
    assert any("MLCC 1uF" in s for s in write)


def run_with_api(path, answers, lookup):
    answers = iter(answers)
    write = []

    def read(prompt):
        write.append(prompt)
        try:
            return next(answers)
        except StopIteration:
            raise EOFError

    PartEntry(path, read=read, write=write.append, lookup=lookup).run()
    return "\n".join(write)


INFO_R = {"farnell": "9237755", "mpn": "RC0805FR-0710KL", "manufacturer": "YAGEO", "type": "R",
           "value": "10kohm", "package": "0805", "description": "Résistance à puce CMS",
           "summary": "9237755: YAGEO RC0805FR-0710KL"}


def test_api_fills_everything_from_the_mpn(csv):
    # MPN typed; the API fills in type, value, package and code: only Enter is needed.
    info = dict(INFO_R, mpn="RC0805FR-0722KL", value="22kohm")
    write = run_with_api(csv, ["RC0805FR-0722KL", "", "", "", "", ""], lambda s: info)
    assert "Farnell 9237755" in write and "-> 22k" in write
    e = load_stock(csv).entries[-1]
    assert (e.type, e.value, e.package, e.mpn, e.farnell) == ("R", "22k", "0805", "RC0805FR-0722KL", "9237755")


def test_api_duplicate_detected_with_the_code_found(csv):
    info = dict(INFO_R, farnell="1414664", mpn="OTHER", type="C", value="100n")
    write = run_with_api(csv, ["OTHER", ""], lambda s: info)
    assert "Already in stock: bin B1" in write


def test_api_list_of_choices(csv):
    close = [dict(INFO_R, mpn="A-1", farnell="111111", summary="111111: A-1"),
               dict(INFO_R, mpn="A-2", farnell="222222", value="47kohm", summary="222222: A-2")]
    write = run_with_api(csv, ["A", "2", "", "", "", "", "", ""], lambda s: close)
    assert "1. 111111: A-1" in write
    e = load_stock(csv).entries[-1]
    assert (e.farnell, e.value, e.mpn) == ("222222", "47k", "A")


def test_api_list_nothing_chosen(csv):
    close = [dict(INFO_R, summary="x")]
    run_with_api(csv, ["A", "", "R", "33k", "0805", "", "", ""], lambda s: close)
    e = load_stock(csv).entries[-1]
    assert (e.value, e.farnell) == ("33k", "")


def test_api_unavailable_manual_entry(csv):
    from bac2bac_kicad.farnell_api import FarnellError

    def broken(s):
        raise FarnellError("Farnell API unreachable")

    write = run_with_api(csv, ["MPN-P", "R", "68k", "0805", "", "", ""], broken)
    assert "Farnell API unavailable" in write
    assert load_stock(csv).entries[-1].value == "68k"


def test_dash_empties_a_suggested_answer(csv):
    run_with_api(csv, ["RC0805FR-0722KL", "", "22k", "", "-", ""], lambda s: dict(INFO_R, mpn="X"))
    assert load_stock(csv).entries[-1].farnell == ""


def test_duplicate_checked_before_the_api(csv):
    calls = []
    write = run_with_api(csv, ["GRM21BR71H104KA01L", ""], lambda s: calls.append(s))
    assert "Already in stock: bin B1" in write
    assert calls == []


def test_ics_without_value_are_not_identical(csv):
    run_entry(csv, ["74LVC1G17", "U", "", "SOT-23-5", "", "", ""])
    write = run_entry(csv, ["OPA356", "U", "", "SOT-23-5", "", "", ""])
    assert "Identical part" not in write
    assert len(load_stock(csv).entries) == 5
