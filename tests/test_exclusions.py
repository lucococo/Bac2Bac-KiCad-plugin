"""Points de test exclus partout, connecteurs hors servante (bac CARTE d'office)."""

from pathlib import Path

from servante_ibom.bom_export import grouper
from servante_ibom.config import Config, charger_config
from servante_ibom.generation import analyser
from servante_ibom.lancer_ibom import commande_ibom
from servante_ibom.matching import Composant, Entree, Index

C0805 = "Capacitor_SMD:C_0805_2012Metric"
SMA = "Connector_Coaxial:SMA_Amphenol_132134-11_Vertical"
INVENTAIRE = [
    Entree("B17", "C", "100n", "0805"),
    Entree("A3", "J", "", "", "897-1262", "3049480"),  # connecteur rangé par erreur dans un bac
    Entree("CARTE", "JP", "Jumper_2_Open", "PINHEADER_1X02"),
]


def test_connecteur_non_reference_est_hors_servante():
    r = Index(INVENTAIRE, hors_servante=["J"]).chercher(Composant("J1", "SMA", SMA))
    assert r.trouve and r.bac == "CARTE" and r.methode == "hors_servante"


def test_connecteur_garde_son_code_farnell_mais_jamais_un_bac_de_servante():
    r = Index(INVENTAIRE, hors_servante=["J"]).chercher(
        Composant("J2", "Conn_01x02", "x:y", {"MPN": "897-1262"})
    )
    assert r.bac == "CARTE" and r.farnell == "3049480"


def test_sans_hors_servante_comportement_inchange():
    assert not Index(INVENTAIRE).chercher(Composant("J1", "SMA", SMA)).trouve


def test_jumpers_jp_ne_sont_pas_des_j():
    r = Index(INVENTAIRE, hors_servante=["J"]).chercher(Composant("JP1", "Jumper_2_Open", "x:PinHeader_1x02"))
    assert r.methode != "hors_servante"


def test_connecteur_dnp_reste_dnp():
    r = Index(INVENTAIRE, hors_servante=["J"]).chercher(Composant("J3", "SMA", SMA, dnp=True))
    assert r.bac == "DNP"


def test_ligne_bom_hors_servante_triee_avec_carte():
    ls = grouper(Index(INVENTAIRE, ["J"]).chercher_tous(
        [Composant("J1", "SMA", SMA), Composant("C1", "100n", C0805), Composant("X1", "?", "x:y")]
    ))
    assert [(l.bac, l.trouve) for l in ls] == [("B17", True), ("CARTE", True), ("?", False)]


def test_analyser_exclut_les_points_de_test(tmp_path):
    csv = tmp_path / "bacs.csv"
    csv.write_text("bac,type,valeur,boitier,mpn,farnell\nB17,C,100n,0805,,\n", encoding="utf-8")
    config = Config(chemin_inventaire=csv)
    composants = [
        Composant("C1", "100n", C0805),
        Composant("TP1", "TP5V", "TestPoint:TestPoint_Pad_D1.0mm"),
        Composant("TP12", "GND", "TestPoint:TestPoint_Pad_D1.0mm"),
        Composant("J1", "SMA", SMA),
    ]
    a = analyser(composants, config)
    assert [c.ref for c in a.exclus] == ["TP1", "TP12"]
    assert [c.ref for c in a.composants] == ["C1", "J1"]
    assert {r for l in a.lignes for r in l.refs} == {"C1", "J1"}
    assert {l.refs_texte: l.bac for l in a.lignes} == {"C1": "B17", "J1": "CARTE"}


def test_config_composants(tmp_path):
    ini = tmp_path / "config.ini"
    ini.write_text("[composants]\nexclus = TP, MH*\nhors_servante = j;P\n", encoding="utf-8")
    c = charger_config(ini)
    assert c.prefixes_exclus == ("TP", "MH") and c.prefixes_hors_servante == ("J", "P")

    ini.write_text("[inventaire]\nchemin = bacs.csv\n", encoding="utf-8")
    c = charger_config(ini)
    assert c.prefixes_exclus == ("TP",) and c.prefixes_hors_servante == ("J",)  # défauts

    ini.write_text("[composants]\nexclus =\nhors_servante =\n", encoding="utf-8")
    c = charger_config(ini)
    assert c.prefixes_exclus == () and c.prefixes_hors_servante == ()  # désactivés


def _commande(tmp_path, prefixes):
    return commande_ibom(
        Path("py.exe"), tmp_path / "ibom" / "gen.py", tmp_path / "carte" / "carte.kicad_pcb",
        Path("x.xml"), Path("bom"), "carte_ibom", prefixes,
    )


def test_blacklist_ibom_fusionnee_avec_celle_de_l_utilisateur(tmp_path):
    (tmp_path / "ibom").mkdir()
    (tmp_path / "carte").mkdir()
    (tmp_path / "ibom" / "config.ini").write_text(
        "[general]\ncomponent_blacklist=H*\n", encoding="utf-8"
    )
    cmd = _commande(tmp_path, ("TP",))
    assert cmd[cmd.index("--blacklist") + 1] == "H*,TP*"  # config.ini global d'iBom

    (tmp_path / "carte" / "ibom.config.ini").write_text(
        "[html_defaults]\nbom_name_format=%p-%r\n[general]\ncomponent_blacklist=MH*,LOGO1,TP*\n",
        encoding="utf-8",
    )
    cmd = _commande(tmp_path, ("TP",))
    assert cmd[cmd.index("--blacklist") + 1] == "MH*,LOGO1,TP*"  # ini du projet d'abord


def test_blacklist_sans_ini_ni_prefixe(tmp_path):
    cmd = _commande(tmp_path, ("TP",))
    assert cmd[cmd.index("--blacklist") + 1] == "TP*"
    assert "--blacklist" not in _commande(tmp_path, ())  # liste de l'utilisateur intacte


def test_ajout_propose_carte_pour_un_connecteur(tmp_path):
    from servante_ibom.ajout import Saisie
    from servante_ibom.inventaire import charger

    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,1k,0805,,\n", encoding="utf-8")
    reponses = iter(["1462645", "J", "SMA", "SMA_AMPHENOL", "", "", ""])  # dernier "" : Bac = CARTE
    Saisie(f, entree=lambda q: next(reponses), sortie=lambda s: None).boucle()
    assert charger(f).entrees[-1].bac == "CARTE"
