"""Cabinet setup and journal shared with the Bac2Bac app."""

import json
from datetime import datetime

import pytest

from servante_ibom.ajout import Saisie
from servante_ibom.cabinet import cabinet_path, journal_path, load_cabinet
from servante_ibom.inventaire import charger
from servante_ibom.journal import log_additions
from servante_ibom.matching import Composant, Entree


@pytest.fixture
def csv(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,1k,0805,,\nA2,R,2k,0805,,\n", encoding="utf-8")
    return f


def setup(csv, **changes):
    drawers = [{"id": "A", "rows": 1, "cols": 2}, {"id": "F", "rows": 2, "cols": 3}]
    cabinet_path(csv).write_text(json.dumps({"drawers": drawers, **changes}), encoding="utf-8")


def test_without_setup_config_ini_is_used(csv):
    inv = charger(csv, bacs_par_tiroir=30)
    assert load_cabinet(csv) is None
    assert inv.capacite("A") == 30
    assert inv.types_hors_servante(["J", "K"]) == ("J", "K")


def test_free_bins_follow_the_size_of_each_drawer(csv):
    setup(csv)
    inv = charger(csv)
    assert (inv.capacite("A"), inv.capacite("F")) == (2, 6)
    assert inv.bacs_libres("A") == []
    assert inv.proposer_bac("R", "3k") == "F1"  # A is full: the next drawer that exists, not B


def test_outside_label_and_types(csv):
    setup(csv, outsideLabel="Shelf", outsideTypes=["k"])
    index = charger(csv).index(["J"])
    assert index.chercher(Composant("K1", "Relay", "x:y")).bac == "SHELF"
    assert index.chercher(Composant("J1", "SMA", "x:y")).bac == "?"


@pytest.mark.parametrize("text", ["{", "[]", "{}", '{"drawers": [{"id": "A"}]}'])
def test_unusable_setup_is_reported(csv, text):
    cabinet_path(csv).write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="bacs.cabinet.json"):
        charger(csv)


def test_journal_has_the_format_of_the_app(csv):
    now = datetime(2026, 1, 2, 3, 4, 5)
    log_additions(csv, [Entree("A3", "R", "10k", "0805", "RES-10K", "123", tolerance="1%")], now)
    log_additions(csv, [Entree("E1", "U", "", "SOIC-8", "LM358"), Entree("CARTE", "J", "SMA")], now)
    text = journal_path(csv).read_text(encoding="utf-8")
    assert text.startswith("# Bac2Bac journal — bacs.csv\n") and text.count("# Bac2Bac journal") == 1
    assert text.endswith(
        "\n## 2026-01-02 03:04:05 — Added to bacs.csv with ajout.py (1 change)\n\n"
        "- [add] R 10k 0805 → A3 (mpn RES-10K, farnell 123, tolerance 1%)\n"
        "\n## 2026-01-02 03:04:05 — Added to bacs.csv with ajout.py (2 changes)\n\n"
        "- [add] U LM358 SOIC-8 → E1 (mpn LM358)\n- [add] J SMA → CARTE\n"
    )


def test_ajout_writes_the_journal(csv):
    answers = iter(["MPN-X", "R", "4k7", "0805", "", "A3", ""])
    Saisie(csv, entree=lambda q: next(answers), sortie=lambda s: None).boucle()
    assert "- [add] R 4k7 0805 → A3 (mpn MPN-X)" in journal_path(csv).read_text(encoding="utf-8")
