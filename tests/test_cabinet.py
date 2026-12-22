"""Cabinet setup and journal shared with the Bac2Bac app."""

import json
from datetime import datetime

import pytest

from bac2bac_kicad.add_parts import PartEntry
from bac2bac_kicad.cabinet import cabinet_path, journal_path, load_cabinet
from bac2bac_kicad.stock import load_stock
from bac2bac_kicad.journal import log_additions
from bac2bac_kicad.matching import Part, Entry


@pytest.fixture
def csv(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,1k,0805,,\nA2,R,2k,0805,,\n", encoding="utf-8")
    return f


def setup(csv, **changes):
    drawers = [{"id": "A", "rows": 1, "cols": 2}, {"id": "F", "rows": 2, "cols": 3}]
    cabinet_path(csv).write_text(json.dumps({"drawers": drawers, **changes}), encoding="utf-8")


def test_without_setup_config_ini_is_used(csv):
    stock = load_stock(csv, bins_per_drawer=30)
    assert load_cabinet(csv) is None
    assert stock.capacity("A") == 30
    assert stock.outside_types(["J", "K"]) == ("J", "K")


def test_free_bins_follow_the_size_of_each_drawer(csv):
    setup(csv)
    stock = load_stock(csv)
    assert (stock.capacity("A"), stock.capacity("F")) == (2, 6)
    assert stock.free_bins("A") == []
    assert stock.suggest_bin("R", "3k") == "F1"  # A is full: the next drawer that exists, not B


def test_outside_label_and_types(csv):
    setup(csv, outsideLabel="Shelf", outsideTypes=["k"])
    index = load_stock(csv).index(["J"])
    assert index.find(Part("K1", "Relay", "x:y")).bin == "SHELF"
    assert index.find(Part("J1", "SMA", "x:y")).bin == "?"


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"drawers": [{"id": "A"}]}'])
def test_unusable_setup_is_reported(csv, text):
    cabinet_path(csv).write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="bacs.cabinet.json"):
        load_stock(csv)


def test_journal_has_the_format_of_the_app(csv):
    now = datetime(2026, 1, 2, 3, 4, 5)
    log_additions(csv, [Entry("A3", "R", "10k", "0805", "RES-10K", "123", tolerance="1%")], now)
    log_additions(csv, [Entry("E1", "U", "", "SOIC-8", "LM358"), Entry("CARTE", "J", "SMA")], now)
    text = journal_path(csv).read_text(encoding="utf-8")
    assert text.startswith("# Bac2Bac journal — bacs.csv\n") and text.count("# Bac2Bac journal") == 1
    assert text.endswith(
        "\n## 2026-01-02 03:04:05 — Added to bacs.csv with add_parts.py (1 change)\n\n"
        "- [add] R 10k 0805 → A3 (mpn RES-10K, farnell 123, tolerance 1%)\n"
        "\n## 2026-01-02 03:04:05 — Added to bacs.csv with add_parts.py (2 changes)\n\n"
        "- [add] U LM358 SOIC-8 → E1 (mpn LM358)\n- [add] J SMA → CARTE\n"
    )


def test_adding_writes_the_journal(csv):
    answers = iter(["MPN-X", "R", "4k7", "0805", "", "A3", ""])
    PartEntry(csv, read=lambda q: next(answers), write=lambda s: None).run()
    assert "- [add] R 4k7 0805 → A3 (mpn MPN-X)" in journal_path(csv).read_text(encoding="utf-8")
