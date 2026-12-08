import pytest

from servante_ibom.ajout import Saisie
from servante_ibom.inventaire import charger

ENTETE = "bac,type,valeur,boitier,mpn,farnell\n"


@pytest.fixture
def csv(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text(
        ENTETE
        + "A1,R,1k,0805,,\n"
        + "A2,R,10k,0805,,\n"
        + "B1,C,100n,0805,GRM21BR71H104KA01L,1414664\n",
        encoding="utf-8",
    )
    return f


def lancer(chemin, reponses):
    """Lance la boucle de saisie avec des réponses scriptées ; renvoie la sortie."""
    reponses = iter(reponses)
    sortie = []

    def entree(invite):
        sortie.append(invite)
        try:
            return next(reponses)
        except StopIteration:
            raise EOFError

    Saisie(chemin, bacs_par_tiroir=42, entree=entree, sortie=sortie.append).boucle()
    return "\n".join(sortie)


def test_ajout_resistance_bac_propose(csv):
    sortie = lancer(csv, ["RC0805FR-074K7L", "R", "4.7k", "Resistor_SMD:R_0805_2012Metric", "", "", "", ""])
    assert "-> 4k7" in sortie and "-> 0805" in sortie
    e = charger(csv).entrees[-1]
    assert (e.bac, e.type, e.valeur, e.boitier, e.mpn) == ("A3", "R", "4k7", "0805", "RC0805FR-074K7L")
    assert (csv.parent / "bacs.csv.bak").exists()


def test_code_farnell_detecte(csv):
    lancer(csv, ["2447230", "R", "22k", "0805", "", "", ""])
    e = charger(csv).entrees[-1]
    assert (e.farnell, e.mpn, e.valeur) == ("2447230", "", "22k")


def test_doublon_renvoie_le_bac_existant(csv):
    sortie = lancer(csv, ["1414664", ""])
    assert "Déjà en stock : bac B1" in sortie
    assert len(charger(csv).entrees) == 3


def test_doublon_mpn_saisi_apres_coup(csv):
    sortie = lancer(csv, ["9999999", "C", "100n", "0805", "grm21br71h104ka01l", ""])
    assert "Déjà en stock : bac B1" in sortie
    assert len(charger(csv).entrees) == 3


def test_bac_occupe_refuse_puis_autre_bac(csv):
    # MPN, type, valeur, boîtier, farnell, bac A1 (occupé), refus du partage, bac A5.
    sortie = lancer(csv, ["MPN-X", "R", "2k2", "0805", "", "A1", "n", "A5", ""])
    assert "Le bac A1 est déjà occupé" in sortie
    assert charger(csv).entrees[-1].bac == "A5"


def test_bac_occupe_partage(csv):
    lancer(csv, ["MPN-Y", "R", "2k2", "0805", "", "A1", "o", ""])
    assert [e.valeur for e in charger(csv).occupants("A1")] == ["1k", "2k2"]


def test_composant_identique_annule(csv):
    sortie = lancer(csv, ["MPN-Z", "R", "10000", "0805", "", "n", ""])
    assert "Composant identique" in sortie and "A2" in sortie
    assert len(charger(csv).entrees) == 3


def test_valeur_illisible_redemandee(csv):
    lancer(csv, ["MPN-W", "C", "cent nano", "n", "100p", "0805", "", "", ""])
    assert charger(csv).entrees[-1].valeur == "100p"


def test_type_obligatoire(csv):
    sortie = lancer(csv, ["MPN-V", "", "123", "U", "", "SOIC-8", "", "", ""])
    assert "Type obligatoire" in sortie
    e = charger(csv).entrees[-1]
    assert (e.type, e.boitier, e.bac) == ("U", "SOIC-8", "C1")  # nouveau type -> tiroir vide


def test_hors_servante_partage_sans_question(csv):
    lancer(csv, ["MPN-A", "J", "SMA", "SMA_Amphenol", "", "carte", ""])
    lancer(csv, ["MPN-B", "J", "RJ45", "RJ45", "", "CARTE", ""])
    assert len(charger(csv).occupants("CARTE")) == 2


def test_fichier_verrouille(csv, monkeypatch):
    from servante_ibom import inventaire

    def refus(*args, **kwargs):
        raise PermissionError

    monkeypatch.setattr(inventaire.os, "replace", refus)
    sortie = lancer(csv, ["MPN-L", "R", "47k", "0805", "", "", ""])
    assert "ouvert dans Excel" in sortie
    assert len(charger(csv).entrees) == 3


def test_recherche_preremplit(csv):
    # Simule le futur branchement de l'API Farnell.
    def rechercher(saisie):
        return {"mpn": "GRM188", "type": "C", "valeur": "1u", "boitier": "0603", "description": "MLCC 1uF"}

    reponses = iter(["3019637", "", "", "", "", ""])
    sortie = []
    Saisie(csv, entree=lambda q: next(reponses, ""), sortie=sortie.append, rechercher=rechercher).boucle()
    e = charger(csv).entrees[-1]
    assert (e.type, e.valeur, e.boitier, e.mpn, e.farnell) == ("C", "1u", "0603", "GRM188", "3019637")
    assert any("MLCC 1uF" in s for s in sortie)


def lancer_avec_api(chemin, reponses, rechercher):
    reponses = iter(reponses)
    sortie = []

    def entree(invite):
        sortie.append(invite)
        try:
            return next(reponses)
        except StopIteration:
            raise EOFError

    Saisie(chemin, entree=entree, sortie=sortie.append, rechercher=rechercher).boucle()
    return "\n".join(sortie)


INFOS_R = {"farnell": "9237755", "mpn": "RC0805FR-0710KL", "fabricant": "YAGEO", "type": "R",
           "valeur": "10kohm", "boitier": "0805", "description": "Résistance à puce CMS",
           "resume": "9237755 : YAGEO RC0805FR-0710KL"}


def test_api_tout_prerempli_mpn_tape(csv):
    # MPN tapé ; l'API remplit type, valeur, boîtier et code : il n'y a qu'à valider.
    infos = dict(INFOS_R, mpn="RC0805FR-0722KL", valeur="22kohm")
    sortie = lancer_avec_api(csv, ["RC0805FR-0722KL", "", "", "", "", ""], lambda s: infos)
    assert "Farnell 9237755" in sortie and "-> 22k" in sortie
    e = charger(csv).entrees[-1]
    assert (e.type, e.valeur, e.boitier, e.mpn, e.farnell) == ("R", "22k", "0805", "RC0805FR-0722KL", "9237755")


def test_api_doublon_detecte_par_le_code_trouve(csv):
    infos = dict(INFOS_R, farnell="1414664", mpn="AUTRE", type="C", valeur="100n")
    sortie = lancer_avec_api(csv, ["AUTRE", ""], lambda s: infos)
    assert "Déjà en stock : bac B1" in sortie


def test_api_liste_de_choix(csv):
    proches = [dict(INFOS_R, mpn="A-1", farnell="111111", resume="111111 : A-1"),
               dict(INFOS_R, mpn="A-2", farnell="222222", valeur="47kohm", resume="222222 : A-2")]
    sortie = lancer_avec_api(csv, ["A", "2", "", "", "", "", "", ""], lambda s: proches)
    assert "1. 111111 : A-1" in sortie
    e = charger(csv).entrees[-1]
    assert (e.farnell, e.valeur, e.mpn) == ("222222", "47k", "A")


def test_api_liste_aucun_choix(csv):
    proches = [dict(INFOS_R, resume="x")]
    lancer_avec_api(csv, ["A", "", "R", "33k", "0805", "", "", ""], lambda s: proches)
    e = charger(csv).entrees[-1]
    assert (e.valeur, e.farnell) == ("33k", "")


def test_api_indisponible_saisie_manuelle(csv):
    from servante_ibom.farnell_api import FarnellErreur

    def panne(s):
        raise FarnellErreur("API Farnell injoignable")

    sortie = lancer_avec_api(csv, ["MPN-P", "R", "68k", "0805", "", "", ""], panne)
    assert "API Farnell indisponible" in sortie
    assert charger(csv).entrees[-1].valeur == "68k"


def test_tiret_vide_un_champ_propose(csv):
    lancer_avec_api(csv, ["RC0805FR-0722KL", "", "22k", "", "-", ""], lambda s: dict(INFOS_R, mpn="X"))
    assert charger(csv).entrees[-1].farnell == ""


def test_doublon_verifie_avant_l_api(csv):
    appels = []
    sortie = lancer_avec_api(csv, ["GRM21BR71H104KA01L", ""], lambda s: appels.append(s))
    assert "Déjà en stock : bac B1" in sortie
    assert appels == []


def test_ci_sans_valeur_pas_identiques(csv):
    lancer(csv, ["74LVC1G17", "U", "", "SOT-23-5", "", "", ""])
    sortie = lancer(csv, ["OPA356", "U", "", "SOT-23-5", "", "", ""])
    assert "Composant identique" not in sortie
    assert len(charger(csv).entrees) == 5
