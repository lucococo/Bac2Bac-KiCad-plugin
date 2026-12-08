import codecs

import pytest

from servante_ibom.inventaire import InventaireModifie, charger, formater_valeur
from servante_ibom.matching import parse_valeur


@pytest.mark.parametrize(
    "texte, type_, attendu",
    [
        ("4.7k", "R", "4k7"),
        ("4K7", "R", "4k7"),
        ("4700", "R", "4k7"),
        ("49.9", "R", "49R9"),
        ("100", "R", "100R"),
        ("0", "R", "0R"),
        ("0.47", "R", "0R47"),
        ("12.4k", "R", "12k4"),
        ("1Meg", "R", "1M"),
        ("2.2M", "R", "2M2"),
        ("0.1uF", "C", "100n"),
        ("100 nF", "C", "100n"),
        ("4.7µF", "C", "4u7"),
        ("22pF", "C", "22p"),
        ("1000p", "C", "1n"),
        ("10uH", "L", "10u"),
        ("TSX3225-25MHz", "Y", "TSX3225-25MHz"),
        ("FerriteBead_Small", "FB", "FerriteBead_Small"),
        ("  Green ", "D", "Green"),
    ],
)
def test_formater_valeur(texte, type_, attendu):
    assert formater_valeur(texte, type_) == attendu


@pytest.mark.parametrize("texte", ["4k7", "49.9", "0.47", "100n", "4.7u", "22p", "1M", "12k4", "6.8n"])
@pytest.mark.parametrize("type_", ["R", "C", "L"])
def test_formater_valeur_conserve_la_valeur(texte, type_):
    assert parse_valeur(formater_valeur(texte, type_)) == pytest.approx(parse_valeur(texte))


# --- Écriture --------------------------------------------------------------------------


def test_ajout_preserve_le_fichier_excel(tmp_path):
    # Excel FR : « ; », cp1252, CRLF, colonne ajoutée à la main, commentaire, accents.
    original = (
        "bac;type;valeur;boîtier;mpn;farnell;quantité\r\n"
        "A1;R;10k;0805;;;une centaine\r\n"
        "# tiroir B : condensateurs;;;;;;\r\n"
        "B1;C;100n;0805;;;\r\n"
    ).encode("cp1252")
    f = tmp_path / "bacs.csv"
    f.write_bytes(original)

    inv = charger(f)
    inv.ajouter(inv.nouvelle_entree("a2", "r", "4.7k", "Resistor_SMD:R_0805_2012Metric"))
    bak = inv.sauvegarder()

    contenu = f.read_bytes()
    assert contenu.startswith(original)  # rien de modifié avant
    assert contenu[len(original):] == b"A2;R;4k7;0805;;;\r\n"
    assert bak.read_bytes() == original
    assert [e.bac for e in charger(f).entrees] == ["A1", "B1", "A2"]


def test_ajout_utf8_avec_bom_sans_second_bom(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_bytes(codecs.BOM_UTF8 + "bac,type,valeur,boitier,mpn,farnell\n".encode())
    inv = charger(f)
    inv.ajouter(inv.nouvelle_entree("D1", "D", "Green", "1206", "VFJD1105W-5C63A-TR"))
    inv.sauvegarder()
    contenu = f.read_bytes()
    assert contenu.count(codecs.BOM_UTF8) == 1
    assert contenu.endswith(b"D1,D,Green,1206,VFJD1105W-5C63A-TR,\n")


def test_fichier_sans_retour_final(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,10k,0805,,", encoding="utf-8")
    inv = charger(f)
    inv.ajouter(inv.nouvelle_entree("A2", "R", "22k", "0805"))
    inv.sauvegarder()
    assert f.read_text(encoding="utf-8").splitlines()[-2:] == ["A1,R,10k,0805,,", "A2,R,22k,0805,,"]


def test_fichier_absent_cree_avec_entete(tmp_path):
    f = tmp_path / "bacs.csv"
    inv = charger(f)
    inv.ajouter(inv.nouvelle_entree("A1", "R", "10k", "0805"))
    assert inv.sauvegarder() is None  # pas de .bak : rien à sauvegarder
    assert f.read_text(encoding="utf-8") == (
        "bac,type,valeur,boitier,mpn,farnell,tension,tolerance,technologie,puissance\n"
        "A1,R,10k,0805,,,,,,\n"
    )


def test_fichier_modifie_entre_temps(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier,mpn,farnell\n", encoding="utf-8")
    inv = charger(f)
    f.write_text("bac,type,valeur,boitier,mpn,farnell\nA1,R,10k,0805,,\n", encoding="utf-8")
    inv.ajouter(inv.nouvelle_entree("A1", "R", "22k", "0805"))
    with pytest.raises(InventaireModifie):
        inv.sauvegarder()


def test_colonne_manquante_refusee(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text("bac,type,valeur,boitier\n", encoding="utf-8")
    inv = charger(f)
    inv.ajouter(inv.nouvelle_entree("A1", "R", "22k", "0805", farnell="123456"))
    with pytest.raises(ValueError, match="mpn, farnell"):
        inv.sauvegarder()


# --- Garde-fous et bacs libres ---------------------------------------------------------


@pytest.fixture
def inv(tmp_path):
    f = tmp_path / "bacs.csv"
    f.write_text(
        "bac,type,valeur,boitier,mpn,farnell\n"
        "A1,R,1k,0805,,\n"
        "A3,R,10k,0805,,\n"
        "A4,R,100k,0805,,\n"
        "B1,C,100n,0805,GRM21BR71H104KA01L,1414664\n"
        "C1,U,,SOT-23-5,74LVC1G17,\n"
        "CARTE,J,SMA,SMA_AMPHENOL,,\n",
        encoding="utf-8",
    )
    return charger(f, bacs_par_tiroir=5)


def test_doublon_par_mpn_ou_farnell(inv):
    assert inv.doublon(mpn="grm21br71h104ka01l").bac == "B1"
    assert inv.doublon(farnell="1414664").bac == "B1"
    assert inv.doublon(mpn="INCONNU", farnell="") is None


def test_meme_triplet(inv):
    assert [e.bac for e in inv.meme_triplet("C", "0.1u", "Capacitor_SMD:C_0805_2012Metric")] == ["B1"]
    assert inv.meme_triplet("C", "100n", "0603") == []


def test_bac_libre_voisin_des_valeurs_proches(inv):
    assert inv.proposer_bac("R", "4k7") == "A2"  # entre 1k (A1) et 10k (A3)
    assert inv.proposer_bac("R", "1M") == "A5"  # après 100k (A4)
    assert inv.proposer_bac("R", "10R") == "A2"  # avant 1k : bac libre le plus proche


def test_type_sans_tiroir_premier_tiroir_vide(inv):
    assert inv.proposer_bac("Q", "") == "D1"  # A, B, C utilisés ; CARTE ignoré


def test_tiroir_plein(inv):
    for n in (2, 5):
        inv.ajouter(inv.nouvelle_entree(f"A{n}", "R", f"{n}k", "0805"))
    assert inv.bacs_libres("A") == []
    assert inv.proposer_bac("R", "4k7") == "D1"


def test_occupants(inv):
    assert [e.valeur for e in inv.occupants("a3")] == ["10k"]
    assert inv.occupants("A2") == []
