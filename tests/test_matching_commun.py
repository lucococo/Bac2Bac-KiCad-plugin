"""Règles de matching communes avec l'application Bac2Bac.

matching_cases.json est le même fichier que test/matching_cases.json dans l'application.
"""

import json
from pathlib import Path

import pytest

from servante_ibom.inventaire import formater_valeur
from servante_ibom.matching import Composant, Entree, Index, normaliser_boitier, parse_valeur

CAS = json.loads((Path(__file__).parent / "matching_cases.json").read_text(encoding="utf-8"))
METHODES = {"mpn": {"mpn"}, "farnell": {"farnell"}, "value": {"triplet", "valeur"}, None: {""}}


@pytest.mark.parametrize("texte, type_, nombre, ecrit", CAS["values"])
def test_valeur(texte, type_, nombre, ecrit):
    v = parse_valeur(texte)
    assert v is None if nombre is None else v == pytest.approx(nombre)
    assert formater_valeur(texte, type_) == ecrit


@pytest.mark.parametrize("empreinte, boitier", CAS["packages"])
def test_boitier(empreinte, boitier):
    assert normaliser_boitier(empreinte) == boitier


@pytest.mark.parametrize("cas", CAS["parts"], ids=lambda c: c["name"])
def test_composant(cas):
    champs = {"MPN": cas.get("mpn", ""), "Farnell": cas.get("farnell", "")}
    r = Index((Entree(**e) for e in CAS["stock"]), CAS["outsideTypes"]).chercher(
        Composant(cas["ref"], cas["value"], cas["footprint"], champs)
    )
    assert [e.bac for e in r.candidats] == cas["bins"], r.alertes
    if cas.get("outside"):
        assert (r.methode, r.bac) == ("hors_servante", "CARTE")
    else:
        assert r.methode in METHODES[cas["via"]]
