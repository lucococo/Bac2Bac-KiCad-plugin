"""Critères complémentaires : tension, tolérance, technologie, puissance."""

import pytest

from servante_ibom.matching import (
    Composant,
    Criteres,
    Entree,
    Index,
    formater_critere,
    normaliser_technologie,
    parse_puissance,
    parse_tension,
    parse_tolerance,
)

C0805 = "Capacitor_SMD:C_0805_2012Metric"
R1206 = "Resistor_SMD:R_1206_3216Metric"


# --- Lecture des grandeurs ------------------------------------------------------------


@pytest.mark.parametrize("texte, attendu", [
    ("50V", 50), ("50 V", 50), ("50VDC", 50), ("6V3", 6.3), ("6.3V", 6.3), ("2,5kV", 2500),
    ("500mV", 0.5), ("50", 50), ("100n/50V", 50), ("10uF 25V X5R", 25), ("", None), ("X7R", None),
])
def test_parse_tension(texte, attendu):
    assert parse_tension(texte) == (pytest.approx(attendu) if attendu is not None else None)


def test_tension_dans_un_texte_libre():
    assert parse_tension("TP5V", nu=False) is None  # étiquette de test point
    assert parse_tension("50", nu=False) is None  # nombre seul : seulement dans un champ dédié
    assert parse_tension("100nF 16V", nu=False) == 16


@pytest.mark.parametrize("texte, attendu", [
    ("0.25W", 0.25), ("250mW", 0.25), ("1/4W", 0.25), ("1/8 W", 0.125), ("2W", 2), ("0.1", 0.1),
    ("10k 1% 0.125W", 0.125), ("Green", None),
])
def test_parse_puissance(texte, attendu):
    assert parse_puissance(texte) == (pytest.approx(attendu) if attendu is not None else None)


@pytest.mark.parametrize("texte, attendu", [
    ("1%", 1), ("± 10%", 10), ("±0.1 %", 0.1), ("0,5%", 0.5), ("5", 5), ("10k 1%", 1), ("X7R", None),
])
def test_parse_tolerance(texte, attendu):
    assert parse_tolerance(texte) == (pytest.approx(attendu) if attendu is not None else None)


def test_normaliser_technologie():
    assert normaliser_technologie("x7r") == "X7R"
    assert normaliser_technologie("NP0") == normaliser_technologie("C0G") == "C0G"
    assert normaliser_technologie("Couche épaisse") == normaliser_technologie("thick film") == "THICKFILM"
    assert normaliser_technologie("Film épais (Double Face)") == "THICKFILM"


def test_formater_critere():
    assert formater_critere("tension", "50 V") == "50V"
    assert formater_critere("tension", "6V3") == "6.3V"
    assert formater_critere("tolerance", "± 1 %") == "1%"
    assert formater_critere("puissance", "1/4W") == "0.25W"
    assert formater_critere("puissance", "250mW") == "0.25W"
    assert formater_critere("technologie", "np0") == "C0G"
    assert formater_critere("technologie", "Couche mince") == "Couche mince"
    assert formater_critere("tension", "beaucoup") == "beaucoup"


# --- Critères d'un composant ----------------------------------------------------------


def test_criteres_depuis_les_champs_du_projet_de_test():
    c = Composant("C3", "10uF", C0805, {"Voltage": "35V", "Tolerance": "20%", "Technology": "X7R"})
    assert c.criteres == Criteres(tension=35, tolerance=20, technologie="X7R")
    assert c.criteres.texte() == "35V 20% X7R"


def test_puissance_rangee_dans_technology():
    # Projet de test : les résistances ont « 0.25W » dans le champ Technology.
    c = Composant("R1", "330", R1206, {"Technology": "0.25W", "Tolerance": "0.1%"})
    assert c.criteres == Criteres(tolerance=0.1, puissance=0.25)


def test_criteres_ecrits_dans_la_valeur():
    assert Composant("C1", "100n/50V X7R", C0805).criteres == Criteres(tension=50, technologie="X7R")
    assert Composant("R1", "10k 1% 1/4W", R1206).criteres == Criteres(tolerance=1, puissance=0.25)


def test_pas_de_critere_lu_dans_la_valeur_d_un_non_passif():
    assert not Composant("TP1", "TP5V", "TestPoint:TestPoint_Pad_D1.0mm").criteres


def test_champs_vides_ou_tilde():
    assert not Composant("C1", "100n", C0805, {"Voltage": "", "Tolerance": "~"}).criteres


# --- Matching -------------------------------------------------------------------------

INVENTAIRE = [
    Entree("B3", "C", "100n", "0805", tension="16V", tolerance="10%", technologie="X7R"),
    Entree("B4", "C", "100n", "0805", tension="50V", tolerance="10%", technologie="X7R"),
    Entree("B5", "C", "100n", "0805", tension="50V", technologie="C0G"),
    Entree("A10", "R", "330R", "1206", tolerance="5%", puissance="0.25W"),
    Entree("A11", "R", "330R", "1206", tolerance="0.1%", puissance="0.125W"),
    Entree("A12", "R", "1k", "1206"),  # sans critères
    Entree("B9", "C", "1u", "0805", mpn="GRM21BR71C105KA01L", tension="16V"),
]


def chercher(ref, valeur, empreinte, **champs):
    return Index(INVENTAIRE).chercher(Composant(ref, valeur, empreinte, champs))


def test_sans_critere_tous_les_bacs_du_triplet():
    assert chercher("C1", "100n", C0805).bac == "B3, B4, B5"


def test_tension_au_moins_egale():
    assert chercher("C1", "100n", C0805, Voltage="25V").bac == "B4, B5"
    assert chercher("C1", "100n", C0805, Voltage="16V").bac == "B3, B4, B5"  # 16V exact d'abord


def test_technologie_identique_np0_egal_c0g():
    assert chercher("C1", "100n", C0805, Technology="NP0").bac == "B5"
    assert chercher("C1", "100n", C0805, Technology="X7R", Voltage="50V").bac == "B4"


def test_aucun_bac_compatible():
    r = chercher("C1", "100n", C0805, Voltage="100V")
    assert not r.trouve and r.bac == "?"
    assert any("bac B4 écarté : tension 50V < 100V" in a for a in r.alertes)


def test_pas_d_alerte_si_un_bac_convient():
    assert chercher("C1", "100n", C0805, Voltage="50V").alertes == []


def test_tolerance_et_puissance():
    assert chercher("R1", "330", R1206, Tolerance="1%").bac == "A11"
    assert chercher("R1", "330", R1206, Technology="0.25W").bac == "A10"
    r = chercher("R1", "330", R1206, Tolerance="1%", Technology="0.25W")
    assert not r.trouve
    assert any("tolérance 5% > 1%" in a for a in r.alertes)
    assert any("puissance 0.125W < 0.25W" in a for a in r.alertes)


def test_ligne_sans_criteres_compatible_mais_apres():
    assert chercher("R1", "1k", R1206, Tolerance="1%").bac == "A12"


def test_classement_criteres_confirmes_d_abord():
    inventaire = [
        Entree("B1", "C", "100n", "0805"),  # tension inconnue
        Entree("B2", "C", "100n", "0805", tension="100V"),  # surdimensionné
        Entree("B3", "C", "100n", "0805", tension="50V"),  # exact
    ]
    r = Index(inventaire).chercher(Composant("C1", "100n", C0805, {"Voltage": "50V"}))
    assert r.bac == "B3, B2, B1"


def test_mpn_trouve_mais_critere_incompatible_signale():
    r = chercher("C2", "1u", C0805, MPN="GRM21BR71C105KA01L", Voltage="50V")
    assert r.methode == "mpn" and r.bac == "B9"
    assert any("tension 16V < 50V (bac B9)" in a for a in r.alertes)


# --- Inventaire et saisie -------------------------------------------------------------


def test_lecture_colonnes_criteres_excel(tmp_path):
    from servante_ibom.inventaire import charger

    f = tmp_path / "bacs.csv"
    f.write_bytes(
        "Bac;Type;Valeur;Boîtier;MPN;Farnell;Tension;Tolérance;Technologie;Puissance\r\n"
        "B4;C;100n;0805;;;50V;10%;X7R;\r\n".encode("cp1252")
    )
    inv = charger(f)
    e = inv.entrees[0]
    assert (e.tension, e.tolerance, e.technologie, e.puissance) == ("50V", "10%", "X7R", "")
    assert inv.colonnes_criteres() == ["tension", "tolerance", "technologie", "puissance"]
    inv.ajouter(inv.nouvelle_entree("B5", "C", "0.1u", "0805", tension="16 V", technologie="np0"))
    inv.sauvegarder()
    assert f.read_bytes().decode("cp1252").splitlines()[-1] == "B5;C;100n;0805;;;16V;;C0G;"


def test_critere_sans_colonne_refuse(tmp_path):
    from servante_ibom.inventaire import charger

    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\n", encoding="utf-8")
    inv = charger(f)
    assert inv.colonnes_criteres() == []
    inv.ajouter(inv.nouvelle_entree("B5", "C", "100n", "0805", tension="16V"))
    with pytest.raises(ValueError, match="tension"):
        inv.sauvegarder()


def test_critere_inconnu(tmp_path):
    from servante_ibom.inventaire import charger

    with pytest.raises(TypeError):
        charger(tmp_path / "x.csv").nouvelle_entree("B5", "C", "100n", "0805", couleur="rouge")


def test_ajout_demande_les_criteres(tmp_path):
    from servante_ibom.ajout import Saisie
    from servante_ibom.inventaire import charger

    f = tmp_path / "bacs.csv"
    f.write_text(
        "bac,type,valeur,boitier,mpn,farnell,tension,tolerance,technologie,puissance\n"
        "B1,C,10n,0805,,,,,,\n",
        encoding="utf-8",
    )
    # MPN, type, valeur, boîtier, tension, tolérance, technologie, Farnell, bac, fin.
    reponses = iter(["CL21B104KBCNNNC", "C", "100n", "0805", "50 V", "±10%", "x7r", "", "", ""])
    sortie = []
    Saisie(f, entree=lambda q: next(reponses), sortie=sortie.append).boucle()
    e = charger(f).entrees[-1]
    assert (e.bac, e.tension, e.tolerance, e.technologie, e.puissance) == ("B2", "50V", "10%", "X7R", "")
    assert "B2 | C 100n 0805 50V 10% X7R MPN CL21B104KBCNNNC" in "\n".join(sortie)


def test_ajout_signale_les_colonnes_absentes(tmp_path):
    from servante_ibom.ajout import Saisie

    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\n", encoding="utf-8")
    reponses = iter(["CL21B104KBCNNNC", "C", "100n", "0805", "", "", ""])
    sortie = []
    Saisie(f, entree=lambda q: next(reponses), sortie=sortie.append).boucle()
    assert any("pas de colonne tension, tolerance, technologie" in s for s in sortie)


# --- Farnell --------------------------------------------------------------------------


def test_produit_farnell_et_controle_bom():
    from types import SimpleNamespace

    from servante_ibom.bom_export import grouper, incoherences_produit
    from servante_ibom.farnell_api import Produit

    p = Produit(
        sku="1828921", mpn="C0603C104K3RACTU", description="KEMET - C0603C104K3RACTU - Condensateur",
        attributs={"Capacité": "0.1 µF", "Tension (DC)": "25 V", "Tolérance de capacité": "± 10%",
                   "Diélectrique": "X7R", "Boîtier de condensateur": "0603 [Métrique 1608]"},
    )
    assert p.caracteristiques == {"tension": "25V", "tolerance": "10%", "technologie": "X7R"}
    assert p.infos()["tension"] == "25V"

    c0603 = "Capacitor_SMD:C_0603_1608Metric"
    (ligne,) = grouper(Index([]).chercher_tous([Composant("C1", "100n", c0603, {"Voltage": "50V"})]))
    assert incoherences_produit(ligne, p) == ["tension 25V < 50V"]
    (ligne,) = grouper(Index([]).chercher_tous([Composant("C1", "100n", c0603, {"Voltage": "16V"})]))
    assert incoherences_produit(ligne, p) == []
    # Produit sans critères (tests existants, SimpleNamespace) : pas de contrôle.
    assert incoherences_produit(ligne, SimpleNamespace(sku="1", type="C", valeur="100n", boitier="0603")) == []
