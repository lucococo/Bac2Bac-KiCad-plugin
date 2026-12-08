from servante_ibom.bom_export import grouper
from servante_ibom.matching import Composant, Entree, Index

INVENTAIRE = [
    Entree("B17", "C", "100n", "0805", "", "1414664"),
    Entree("A23", "R", "10k", "0805", "", ""),
    Entree("A5", "R", "33R", "0805", "", ""),
    Entree("CARTE", "J", "SMA", "SMA_AMPHENOL", "", ""),
    Entree("A9", "R", "50R", "1206", "FC1206K50R0FST0", ""),
]
R0805 = "Resistor_SMD:R_0805_2012Metric"
C0805 = "Capacitor_SMD:C_0805_2012Metric"


def lignes(composants):
    return grouper(Index(INVENTAIRE).chercher_tous(composants))


def test_regroupe_valeurs_equivalentes_et_trie_les_refs():
    ls = lignes([Composant("C10", "100nF", C0805), Composant("C2", "0.1u", C0805), Composant("C1", "100n", C0805)])
    assert len(ls) == 1
    l = ls[0]
    assert (l.refs, l.quantite, l.bac, l.farnell, l.source_farnell) == (["C1", "C2", "C10"], 3, "B17", "1414664", "inventaire")


def test_ordre_servante_puis_hors_servante_puis_non_trouves_puis_dnp():
    ls = lignes([
        Composant("C1", "DNP", C0805),
        Composant("R9", "22k", R0805),
        Composant("J1", "SMA", "Connector_Coaxial:SMA_Amphenol_132134-11_Vertical"),
        Composant("R1", "10k", R0805),
        Composant("C2", "100n", C0805),
        Composant("R2", "33R", R0805),
    ])
    assert [l.bac for l in ls] == ["A5", "A23", "B17", "CARTE", "?", "DNP"]


def test_alertes_regroupees_par_message():
    champs = {"Ref_manufacturer": "FC1206K50R0FST0"}
    ls = lignes([Composant(f"R{i}", "50", R0805, dict(champs)) for i in (28, 4, 29)])
    assert len(ls) == 1
    assert ls[0].alertes_texte() == ["R4, R28, R29 : MPN FC1206K50R0FST0 : boîtier 0805 ≠ 1206 (bac A9)"]


def test_farnell_du_symbole_separe_les_lignes():
    ls = lignes([Composant("C1", "100n", C0805), Composant("C2", "100n", C0805, {"Farnell": "9999999"})])
    assert sorted((l.refs_texte, l.farnell, l.source_farnell) for l in ls) == [
        ("C1", "1414664", "inventaire"),
        ("C2", "9999999", "symbole"),
    ]


def test_mpn_a_copier_et_terme_de_recherche():
    ls = lignes([
        Composant("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        Composant("R7", "22k", R0805),
        Composant("C2", "100n", C0805),
        Composant("R4", "50", R0805, {"Ref_manufacturer": "FC1206K50R0FST0"}),
    ])
    par_ref = {l.refs[0]: l for l in ls}
    assert (par_ref["U1"].mpn_ou_valeur, par_ref["U1"].terme_recherche) == ("W5500", "W5500")
    assert (par_ref["R7"].mpn_ou_valeur, par_ref["R7"].terme_recherche) == ("", "résistance 22k 0805")
    assert par_ref["C2"].terme_recherche == "1414664"  # code Farnell connu
    assert par_ref["R4"].mpn_ou_valeur == "FC1206K50R0FST0"
    assert par_ref["C2"].texte_ligne() == "B17\t1\tC2\t100n\t0805\t\t\t1414664"


def test_url_recherche():
    from servante_ibom.farnell_api import url_recherche

    assert url_recherche("résistance 22k 0805") == "https://fr.farnell.com/search?st=r%C3%A9sistance%2022k%200805"
    assert url_recherche("RC0805FR-0710KL") == "https://fr.farnell.com/search?st=RC0805FR-0710KL"


# --- Codes Farnell manquants, exports ----------------------------------------------------

from types import SimpleNamespace as Produit

from servante_ibom.bom_export import (
    completer_farnell,
    ecrire_bom_farnell,
    ecrire_extra_data,
    lignes_a_referencer,
    verifier_farnell,
)


def test_completer_farnell_et_controle_de_coherence():
    ls = lignes([
        Composant("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm"),
        Composant("D1", "MRBS140", "Diode_SMD:D_SMC", {"Ref_manfacturer": "MBRS540T3G"}),
        Composant("C5", "47p", C0805, {"Ref_manufacturer": "C1206C104J5RACTU"}),  # MPN d'un 100n
        Composant("C7", "10uF", C0805, {"Ref_manufacturer": "C3216X7R1V106M160AC"}),  # MPN d'un 1206
        Composant("R7", "22k", R0805),  # pas de MPN : rien à chercher
    ])
    catalogue = {
        "MBRS540T3G": Produit(sku="2101838", type="D", valeur="", boitier="SMC"),
        "C1206C104J5RACTU": Produit(sku="1650885", type="C", valeur="0.1µF", boitier="1206"),
        "C3216X7R1V106M160AC": Produit(sku="2525181", type="C", valeur="10µF", boitier="1206"),
    }
    cherches = []

    def chercher(mpn):
        cherches.append(mpn)
        return catalogue.get(mpn)

    messages = completer_farnell(ls, chercher)
    par_ref = {l.refs[0]: l for l in ls}
    assert (par_ref["D1"].farnell, par_ref["D1"].source_farnell) == ("2101838", "api")
    assert par_ref["C5"].farnell == "" and "valeur 0.1µF ≠ 47p" in " ".join(par_ref["C5"].alertes)
    assert par_ref["C7"].farnell == "" and "boîtier 1206 ≠ 0805" in " ".join(par_ref["C7"].alertes)
    assert "R7" not in " ".join(cherches)
    assert messages[0] == "1 code(s) Farnell trouvé(s) par l'API."
    assert [l.refs[0] for l in lignes_a_referencer(ls)] == ["C5", "C7", "R7", "U1"]


def test_completer_farnell_api_en_panne():
    ls = lignes([Composant("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm")])

    def panne(mpn):
        raise RuntimeError("API Farnell injoignable")

    assert completer_farnell(ls, panne) == ["Recherche Farnell interrompue : API Farnell injoignable"]


def test_test_points_regroupes_par_mpn():
    tp = "Lucas_Local:TestPoint-loop-D1mm"
    ls = lignes([Composant(f"TP{i}", v, tp, {"Ref_manufacturer": "262-2220"})
                 for i, v in [(3, "TP24V"), (7, "TP5V"), (28, "TPAD1")]])
    assert len(ls) == 1
    assert (ls[0].quantite, ls[0].valeur) == (3, "TP24V, TP5V, TPAD1")


def test_bom_farnell_csv(tmp_path):
    ls = lignes([Composant("C1", "100n", C0805), Composant("C2", "100n", C0805),
                 Composant("R7", "22k", R0805), Composant("C9", "DNP", C0805)])
    f = tmp_path / "bom.csv"
    assert ecrire_bom_farnell(f, ls, nombre_cartes=5) == 2
    contenu = f.read_text(encoding="utf-8-sig").splitlines()
    assert contenu[0].startswith("Code Farnell,Quantité,Qté par carte")
    assert contenu[1] == '1414664,10,2,"C1, C2",100n,0805,,Capacitor_SMD:C_0805_2012Metric,,B17'
    assert contenu[2].startswith(",5,1,R7,22k")  # sans code : gardé, après


def test_extra_data_ibom(tmp_path):
    from servante_ibom.lancer_ibom import commande_ibom  # noqa: F401  (import sans KiCad)

    ls = lignes([Composant("C1", "100n", C0805, {"Ref_manufacturer": "GRM"}),
                 Composant("C9", "DNP", C0805)])
    f = tmp_path / "extra.xml"
    ecrire_extra_data(f, ls, {"C1": {"Reference": "C1", "Value": "100n", "Ref_manufacturer": "GRM"}, "C9": {}})

    # Relu avec le même analyseur qu'iBom (xml.dom.minidom).
    from xml.dom import minidom

    champs = {}
    for comp in minidom.parse(str(f)).getElementsByTagName("comp"):
        champs[comp.attributes["ref"].value] = {
            fld.attributes["name"].value: "".join(n.data for n in fld.childNodes) for fld in comp.getElementsByTagName("field")
        }
    assert champs["C1"] == {"Ref_manufacturer": "GRM", "Bac": "B17", "Farnell": "1414664", "MPN": "GRM"}
    assert champs["C9"]["kicad_dnp"] == "DNP" and champs["C9"]["Bac"] == "DNP"


def test_commande_ibom():
    from pathlib import Path

    from servante_ibom.lancer_ibom import commande_ibom

    cmd = commande_ibom(Path("py.exe"), Path("gen.py"), Path("carte.kicad_pcb"), Path("x.xml"), Path("bom"), "carte_ibom")
    assert cmd[:3] == ["py.exe", "gen.py", "carte.kicad_pcb"]
    assert "--use-ini" in cmd and "--no-browser" in cmd
    assert cmd[cmd.index("--show-fields") + 1] == "Value,Footprint,Bac,Farnell,MPN"
    assert cmd[cmd.index("--dnp-field") + 1] == "kicad_dnp"
    assert cmd[cmd.index("--name-format") + 1] == "carte_ibom"


def test_verifier_farnell_garde_les_codes_valides_et_remplace_les_perimes():
    ls = lignes([
        Composant("C1", "100n", C0805),  # 1414664 via bacs.csv : valide
        Composant("U1", "W5500", "Package_QFP:LQFP-48_7x7mm_P0.5mm", {"supplier_ref": "2101838"}),  # valide
        Composant("U2", "LM358", "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm",
                  {"Supplier_Ref": "1111111", "MPN": "LM358DR"}),  # plus fabriqué
        Composant("R9", "50R", "Resistor_SMD:R_1206_3216Metric",
                  {"Ref_supplier": "71-FC1206K50R0FST0"}),  # code Mouser : inconnu chez Farnell
    ])
    codes = {
        "1414664": Produit(sku="1414664", statut="STOCKED", vivant=True),
        "2101838": Produit(sku="2101838", statut="DIRECT_SHIP", vivant=True),
        "1111111": Produit(sku="1111111", statut="NO_LONGER_MANUFACTURED", vivant=False),
    }
    verifies = []

    def verifier(code):
        verifies.append(code)
        return codes.get(code)

    messages = verifier_farnell(ls, verifier)
    par_ref = {l.refs[0]: l for l in ls}
    assert (par_ref["C1"].farnell, par_ref["U1"].farnell) == ("1414664", "2101838")
    assert par_ref["U2"].farnell == "" and "NO_LONGER_MANUFACTURED" in " ".join(par_ref["U2"].alertes)
    assert par_ref["R9"].farnell == "" and "introuvable" in " ".join(par_ref["R9"].alertes)
    assert messages == ["4 code(s) Farnell existant(s) vérifié(s), 2 périmé(s)."]

    # Seuls les codes périmés sont recherchés par MPN ; un remplaçant périmé n'est pas retenu.
    cherches = []

    def chercher(mpn):
        cherches.append(mpn)
        return {
            "LM358DR": Produit(sku="2294599", type="U", valeur="", boitier="SOIC-8", vivant=True),
            "FC1206K50R0FST0": Produit(sku="3333333", type="R", valeur="50ohm", boitier="1206",
                                       statut="NO_LONGER_STOCKED", vivant=False),
        }.get(mpn)

    completer_farnell(ls, chercher)
    assert "W5500" not in cherches
    assert (par_ref["U2"].farnell, par_ref["U2"].source_farnell) == ("2294599", "api")
    assert par_ref["R9"].farnell == ""


def test_verifier_farnell_api_en_panne_garde_les_codes():
    ls = lignes([Composant("C1", "100n", C0805)])

    def panne(code):
        raise RuntimeError("API Farnell injoignable")

    assert verifier_farnell(ls, panne) == ["Vérification des codes Farnell interrompue : API Farnell injoignable"]
    assert ls[0].farnell == "1414664"
