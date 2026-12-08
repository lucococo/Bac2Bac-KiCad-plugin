import pytest

from servante_ibom.matching import (
    Composant,
    Entree,
    Index,
    cle_valeur,
    normaliser_boitier,
    normaliser_type,
    parse_valeur,
)


# --- Valeurs -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "texte, attendu",
    [
        ("4k7", 4700),
        ("4K7", 4700),
        ("4.7k", 4700),
        ("4,7k", 4700),
        ("4.7 kΩ", 4700),
        ("10k 1%", 10_000),
        ("100n", 1e-7),
        ("100nF", 1e-7),
        ("100 nF", 1e-7),
        ("0.1u", 1e-7),
        ("0.1µF", 1e-7),
        ("100n/50V", 1e-7),
        ("10uF 25V", 1e-5),
        ("2R2", 2.2),
        ("0R", 0),
        ("10R", 10),
        ("100", 100),
        ("1M", 1e6),
        ("1Meg", 1e6),
        ("1m", 1e-3),
        ("4u7", 4.7e-6),
        ("22pF", 22e-12),
        ("10uH", 1e-5),
        ("16MHz", 16e6),
        ("100 ohm", 100),
    ],
)
def test_parse_valeur(texte, attendu):
    assert parse_valeur(texte) == pytest.approx(attendu)


@pytest.mark.parametrize(
    "texte", ["", None, "DNP", "STM32G431CBT6", "1N4148", "2N7002", "74HC00", "BC847", "4.7k5"]
)
def test_parse_valeur_non_numerique(texte):
    assert parse_valeur(texte) is None


def test_cle_valeur_equivalences():
    assert cle_valeur("100n", "C") == cle_valeur("0.1uF", "C") == cle_valeur("100 nF", "C")
    assert cle_valeur("4k7", "R") == cle_valeur("4700", "R")
    assert cle_valeur("1M", "R") != cle_valeur("1m", "R")


def test_cle_valeur_non_passif_texte():
    assert cle_valeur("stm32 g431", "U") == ("txt", "STM32G431")


# --- Boîtiers ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "empreinte, attendu",
    [
        ("Capacitor_SMD:C_0603_1608Metric", "0603"),
        ("Resistor_SMD:R_0805_2012Metric_Pad1.20x1.40mm_HandSolder", "0805"),
        ("Inductor_SMD:L_1210_3225Metric", "1210"),
        ("LED_SMD:LED_0603_1608Metric", "0603"),
        ("Package_QFP:LQFP-48_7x7mm_P0.5mm", "LQFP-48"),
        ("Package_SO:SOIC-8_3.9x4.9mm_P1.27mm", "SOIC-8"),
        ("Package_SO:TSSOP-20_4.4x6.5mm_P0.65mm", "TSSOP-20"),
        ("Package_DFN_QFN:QFN-32-1EP_5x5mm_P0.5mm_EP3.45x3.45mm", "QFN-32"),
        ("Package_TO_SOT_SMD:SOT-23", "SOT-23"),
        ("Package_TO_SOT_SMD:SOT-23-3", "SOT-23"),
        ("Package_TO_SOT_SMD:SOT-23-5", "SOT-23-5"),
        ("Package_TO_SOT_SMD:SOT-223-3_TabPin2", "SOT-223"),
        ("Diode_SMD:D_SOD-123", "SOD-123"),
        ("Diode_SMD:D_SMA", "SMA"),
        ("Capacitor_SMD:CP_Elec_6.3x5.4", "ELEC_6.3X5.4"),
        # Idempotence : la forme courte saisie dans bacs.csv reste identique.
        ("0603", "0603"),
        ("LQFP-48", "LQFP-48"),
        ("sot-23", "SOT-23"),
        ("", ""),
    ],
)
def test_normaliser_boitier(empreinte, attendu):
    assert normaliser_boitier(empreinte) == attendu


@pytest.mark.parametrize(
    "ref, attendu",
    [("R12", "R"), ("C1", "C"), ("U3", "U"), ("IC2", "U"), ("LED1", "LED"), ("c", "C"), ("", "")],
)
def test_normaliser_type(ref, attendu):
    assert normaliser_type(ref) == attendu


# --- Recherche -----------------------------------------------------------------------

INVENTAIRE = [
    Entree("A17", "C", "100n", "0603", "GRM188R71H104KA93D", "1828921"),
    Entree("A18", "C", "100nF", "0805", "", ""),
    Entree("A03", "R", "4k7", "0603", "", "2059305"),
    Entree("B12", "U", "", "LQFP-48", "STM32G431CBT6", "3369460"),
    Entree("C01", "R", "10k", "0603", "", ""),
    Entree("C02", "R", "10k", "0603", "", "9330399"),  # même composant dans deux bacs
]


@pytest.fixture
def index():
    return Index(INVENTAIRE)


def test_triplet_valeur_ecrite_autrement(index):
    r = index.chercher(Composant("C5", "0.1uF", "Capacitor_SMD:C_0603_1608Metric"))
    assert r.methode == "triplet"
    assert r.bac == "A17"
    assert r.farnell == "1828921"


def test_triplet_distingue_les_boitiers(index):
    r = index.chercher(Composant("C9", "100n", "Capacitor_SMD:C_0805_2012Metric"))
    assert r.bac == "A18"
    assert r.farnell == ""


def test_ic_par_value(index):
    r = index.chercher(Composant("U1", "STM32G431CBT6", "Package_QFP:LQFP-48_7x7mm_P0.5mm"))
    assert r.methode == "mpn"
    assert r.bac == "B12"


def test_champ_mpn_prioritaire(index):
    c = Composant(
        "C2", "100n", "Capacitor_SMD:C_0603_1608Metric", {"mpn": "grm188r71h104ka93d"}
    )
    r = index.chercher(c)
    assert r.methode == "mpn"
    assert r.bac == "A17"


def test_farnell_du_symbole_prioritaire(index):
    c = Composant("R1", "4.7k", "Resistor_SMD:R_0603_1608Metric", {"Farnell": "1234567"})
    r = index.chercher(c)
    assert r.bac == "A03"
    assert r.source_farnell == ("1234567", "symbole")


def test_plusieurs_bacs(index):
    r = index.chercher(Composant("R4", "10k", "Resistor_SMD:R_0603_1608Metric"))
    assert r.bac == "C01, C02"
    assert r.source_farnell == ("9330399", "inventaire")


def test_non_trouve(index):
    r = index.chercher(Composant("R7", "220", "Resistor_SMD:R_0603_1608Metric"))
    assert not r.trouve
    assert r.bac == "?"
    assert r.farnell == ""


def test_valeur_passive_jamais_prise_pour_un_mpn():
    # Une résistance de valeur « 100n » ne doit pas matcher un MPN « 100N ».
    idx = Index([Entree("Z1", "U", "", "SOIC-8", "100N", "")])
    r = idx.chercher(Composant("R1", "100n", "Resistor_SMD:R_0603_1608Metric"))
    assert not r.trouve


# --- Cas réels : multi_analog_sampler_v0.kicad_pcb (KiCad 10) ---------------------------


@pytest.mark.parametrize(
    "valeur, attendu",
    [
        ("47p", 47e-12),
        ("62p", 62e-12),
        ("2.2uF", 2.2e-6),
        ("6.8nF", 6.8e-9),
        ("10µH", 10e-6),
        ("4.6uH", 4.6e-6),
        ("100K", 1e5),
        ("121K", 121e3),
        ("12k4", 12.4e3),
        ("49.9R", 49.9),
        ("50", 50),
        ("330", 330),
        ("33R", 33),
    ],
)
def test_valeurs_projet_reel(valeur, attendu):
    assert parse_valeur(valeur) == pytest.approx(attendu)


@pytest.mark.parametrize(
    "empreinte, attendu",
    [
        ("Injext_FP:D_SOD-323_HandSoldering", "SOD-323"),
        ("Diode_SMD:D_SOD-323_HandSoldering", "SOD-323"),
        ("Diode_SMD:D_SMC", "SMC"),
        ("LED_SMD:LED_1206_3216Metric", "1206"),
        ("Inductor_SMD:L_1206_3216Metric", "1206"),
        ("Package_TO_SOT_SMD:TSOT-23-5", "TSOT-23-5"),
        ("Package_TO_SOT_SMD:TSOT-23-6", "TSOT-23-6"),
        ("Package_SO:SOIC-16W_7.5x10.3mm_P1.27mm", "SOIC-16W"),
        ("Package_SO:SSOP-8_3.9x5.05mm_P1.27mm", "SSOP-8"),
        ("Package_QFP:TQFP-128_14x14mm_P0.4mm", "TQFP-128"),
        ("ICs And Semiconductors SMD:SOT95P280X90-5N", "SOT-23-5"),
        ("SOT95P280X100-3N", "SOT-23"),
    ],
)
def test_boitiers_projet_reel(empreinte, attendu):
    assert normaliser_boitier(empreinte) == attendu


@pytest.mark.parametrize("nom_champ", ["Ref_manufacturer", "Ref_manfacturer", "Manufacturer Part Number"])
def test_champs_mpn_du_projet(nom_champ):
    idx = Index([Entree("A05", "C", "10u", "0805", "C3216X7R1V106M160AC", "")])
    c = Composant("C7", "10uF", "Capacitor_SMD:C_0805_2012Metric", {nom_champ: "C3216X7R1V106M160AC"})
    r = idx.chercher(c)
    assert (r.methode, r.bac) == ("mpn", "A05")


def test_tous_les_champs_mpn_sont_essayes():
    # IC1 : « Manufacturer Part Number » = ADP151AUJZ-3.3, Value = ADP151AUJZ-3.3-R7.
    idx = Index([Entree("B03", "U", "", "SOT-23-5", "ADP151AUJZ-3.3-R7", "")])
    c = Composant(
        "IC1",
        "ADP151AUJZ-3.3-R7",
        "ICs And Semiconductors SMD:SOT95P280X90-5N",
        {"Manufacturer Part Number": "ADP151AUJZ-3.3", "Part Number": "ADP151AUJZ-3.3-R7"},
    )
    r = idx.chercher(c)
    assert r.bac == "B03"
    assert r.alertes == []  # SOT95P280X90-5N reconnu comme SOT-23-5


def test_mpn_copie_colle_rejete():
    # C5 vaut 47p mais porte le MPN d'un 100 nF : il ne doit pas aller dans le bac du 100 nF.
    idx = Index(
        [
            Entree("A17", "C", "100n", "0805", "C1206C104J5RACTU", ""),
            Entree("A20", "C", "47p", "0805", "", ""),
        ]
    )
    c = Composant("C5", "47p", "Capacitor_SMD:C_0805_2012Metric", {"Ref_manufacturer": "C1206C104J5RACTU"})
    r = idx.chercher(c)
    assert (r.methode, r.bac) == ("triplet", "A20")
    assert r.alertes and "valeur" in r.alertes[0]


def test_mpn_d_un_autre_type_rejete():
    # C27 porte le MPN d'une LED.
    idx = Index([Entree("D02", "LED", "Green", "1206", "VFJD1105W-5C63A-TR", "")])
    c = Composant("C27", "1u", "Capacitor_SMD:C_0805_2012Metric", {"Ref_manufacturer": "VFJD1105W-5C63A-TR"})
    r = idx.chercher(c)
    assert not r.trouve
    assert "type" in r.alertes[0]


def test_led_reference_d_acceptee():
    idx = Index([Entree("D02", "LED", "Green", "1206", "VFJD1105W-5C63A-TR", "")])
    c = Composant("D2", "Green", "LED_SMD:LED_1206_3216Metric", {"Ref_manfacturer": "VFJD1105W-5C63A-TR"})
    r = idx.chercher(c)
    assert (r.bac, r.alertes) == ("D02", [])


@pytest.mark.parametrize(
    "composant",
    [
        Composant("C25", "DNP", "Capacitor_SMD:C_0805_2012Metric"),
        Composant("C3", "NC", "Capacitor_SMD:C_0805_2012Metric"),
        Composant("N1", "Housing", "Injext_FP:DIN_rail_case_155x85", dnp=True),
    ],
)
def test_non_montes(composant):
    r = Index(INVENTAIRE).chercher(composant)
    assert (r.methode, r.bac, r.trouve) == ("non_monte", "DNP", False)


def test_quartz_par_value():
    idx = Index([Entree("E01", "Y", "25MHz", "3225", "TSX3225-25MHz", "")])
    c = Composant("Y1", "TSX3225-25MHz", "Crystal:Crystal_SMD_SeikoEpson_TSX3225-4Pin_3.2x2.5mm")
    r = idx.chercher(c)
    assert (r.methode, r.bac) == ("mpn", "E01")


def test_boitier_different_signale_sans_rejet():
    # R28 : MPN d'une 1206 sur une empreinte 0805.
    idx = Index([Entree("A09", "R", "50", "1206", "FC1206K50R0FST0", "")])
    c = Composant("R28", "50", "Resistor_SMD:R_0805_2012Metric", {"Ref_manufacturer": "FC1206K50R0FST0"})
    r = idx.chercher(c)
    assert r.bac == "A09"
    assert "boîtier 0805 ≠ 1206" in r.alertes[0]
