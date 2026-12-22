import pytest

from bac2bac_kicad.matching import (
    Part,
    Entry,
    Index,
    value_key,
    normalize_package,
    normalize_type,
    parse_value,
)


# --- Values --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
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
def test_parse_value(text, expected):
    assert parse_value(text) == pytest.approx(expected)


@pytest.mark.parametrize(
    "text", ["", None, "DNP", "STM32G431CBT6", "1N4148", "2N7002", "74HC00", "BC847", "4.7k5"]
)
def test_parse_value_not_a_number(text):
    assert parse_value(text) is None


def test_value_key_equivalences():
    assert value_key("100n", "C") == value_key("0.1uF", "C") == value_key("100 nF", "C")
    assert value_key("4k7", "R") == value_key("4700", "R")
    assert value_key("1M", "R") != value_key("1m", "R")


def test_value_key_of_a_non_passive_is_text():
    assert value_key("stm32 g431", "U") == ("txt", "STM32G431")


# --- Packages ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "footprint, expected",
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
        # The short name written in bacs.csv stays the same.
        ("0603", "0603"),
        ("LQFP-48", "LQFP-48"),
        ("sot-23", "SOT-23"),
        ("", ""),
    ],
)
def test_normalize_package(footprint, expected):
    assert normalize_package(footprint) == expected


@pytest.mark.parametrize(
    "ref, expected",
    [("R12", "R"), ("C1", "C"), ("U3", "U"), ("IC2", "U"), ("LED1", "LED"), ("c", "C"), ("", "")],
)
def test_normalize_type(ref, expected):
    assert normalize_type(ref) == expected


# --- Search --------------------------------------------------------------------------

STOCK = [
    Entry("A17", "C", "100n", "0603", "GRM188R71H104KA93D", "1828921"),
    Entry("A18", "C", "100nF", "0805", "", ""),
    Entry("A03", "R", "4k7", "0603", "", "2059305"),
    Entry("B12", "U", "", "LQFP-48", "STM32G431CBT6", "3369460"),
    Entry("C01", "R", "10k", "0603", "", ""),
    Entry("C02", "R", "10k", "0603", "", "9330399"),  # same part in two bins
]


@pytest.fixture
def index():
    return Index(STOCK)


def test_value_written_another_way(index):
    r = index.find(Part("C5", "0.1uF", "Capacitor_SMD:C_0603_1608Metric"))
    assert r.method == "type_value_package"
    assert r.bin == "A17"
    assert r.farnell == "1828921"


def test_packages_are_told_apart(index):
    r = index.find(Part("C9", "100n", "Capacitor_SMD:C_0805_2012Metric"))
    assert r.bin == "A18"
    assert r.farnell == ""


def test_ic_by_value(index):
    r = index.find(Part("U1", "STM32G431CBT6", "Package_QFP:LQFP-48_7x7mm_P0.5mm"))
    assert r.method == "mpn"
    assert r.bin == "B12"


def test_mpn_field_comes_first(index):
    c = Part(
        "C2", "100n", "Capacitor_SMD:C_0603_1608Metric", {"mpn": "grm188r71h104ka93d"}
    )
    r = index.find(c)
    assert r.method == "mpn"
    assert r.bin == "A17"


def test_farnell_code_of_the_symbol_comes_first(index):
    c = Part("R1", "4.7k", "Resistor_SMD:R_0603_1608Metric", {"Farnell": "1234567"})
    r = index.find(c)
    assert r.bin == "A03"
    assert r.farnell_source == ("1234567", "symbol")


def test_several_bins(index):
    r = index.find(Part("R4", "10k", "Resistor_SMD:R_0603_1608Metric"))
    assert r.bin == "C01, C02"
    assert r.farnell_source == ("9330399", "stock")


def test_not_found(index):
    r = index.find(Part("R7", "220", "Resistor_SMD:R_0603_1608Metric"))
    assert not r.found
    assert r.bin == "?"
    assert r.farnell == ""


def test_passive_value_never_taken_for_an_mpn():
    # A resistor with the value "100n" must not match the MPN "100N".
    idx = Index([Entry("Z1", "U", "", "SOIC-8", "100N", "")])
    r = idx.find(Part("R1", "100n", "Resistor_SMD:R_0603_1608Metric"))
    assert not r.found


# --- Real cases: multi_analog_sampler_v0.kicad_pcb (KiCad 10) ----------------------------


@pytest.mark.parametrize(
    "value, expected",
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
def test_values_of_a_real_project(value, expected):
    assert parse_value(value) == pytest.approx(expected)


@pytest.mark.parametrize(
    "footprint, expected",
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
def test_packages_of_a_real_project(footprint, expected):
    assert normalize_package(footprint) == expected


@pytest.mark.parametrize("field_name", ["Ref_manufacturer", "Ref_manfacturer", "Manufacturer Part Number"])
def test_mpn_fields_of_the_project(field_name):
    idx = Index([Entry("A05", "C", "10u", "0805", "C3216X7R1V106M160AC", "")])
    c = Part("C7", "10uF", "Capacitor_SMD:C_0805_2012Metric", {field_name: "C3216X7R1V106M160AC"})
    r = idx.find(c)
    assert (r.method, r.bin) == ("mpn", "A05")


def test_all_the_mpn_fields_are_tried():
    # IC1: "Manufacturer Part Number" = ADP151AUJZ-3.3, Value = ADP151AUJZ-3.3-R7.
    idx = Index([Entry("B03", "U", "", "SOT-23-5", "ADP151AUJZ-3.3-R7", "")])
    c = Part(
        "IC1",
        "ADP151AUJZ-3.3-R7",
        "ICs And Semiconductors SMD:SOT95P280X90-5N",
        {"Manufacturer Part Number": "ADP151AUJZ-3.3", "Part Number": "ADP151AUJZ-3.3-R7"},
    )
    r = idx.find(c)
    assert r.bin == "B03"
    assert r.warnings == []  # SOT95P280X90-5N recognized as SOT-23-5


def test_copied_mpn_rejected():
    # C5 is 47p but has the MPN of a 100 nF: it must not go to the bin of the 100 nF.
    idx = Index(
        [
            Entry("A17", "C", "100n", "0805", "C1206C104J5RACTU", ""),
            Entry("A20", "C", "47p", "0805", "", ""),
        ]
    )
    c = Part("C5", "47p", "Capacitor_SMD:C_0805_2012Metric", {"Ref_manufacturer": "C1206C104J5RACTU"})
    r = idx.find(c)
    assert (r.method, r.bin) == ("type_value_package", "A20")
    assert r.warnings and "value" in r.warnings[0]


def test_mpn_of_another_type_rejected():
    # C27 has the MPN of a LED.
    idx = Index([Entry("D02", "LED", "Green", "1206", "VFJD1105W-5C63A-TR", "")])
    c = Part("C27", "1u", "Capacitor_SMD:C_0805_2012Metric", {"Ref_manufacturer": "VFJD1105W-5C63A-TR"})
    r = idx.find(c)
    assert not r.found
    assert "type" in r.warnings[0]


def test_led_with_a_d_reference_accepted():
    idx = Index([Entry("D02", "LED", "Green", "1206", "VFJD1105W-5C63A-TR", "")])
    c = Part("D2", "Green", "LED_SMD:LED_1206_3216Metric", {"Ref_manfacturer": "VFJD1105W-5C63A-TR"})
    r = idx.find(c)
    assert (r.bin, r.warnings) == ("D02", [])


@pytest.mark.parametrize(
    "part",
    [
        Part("C25", "DNP", "Capacitor_SMD:C_0805_2012Metric"),
        Part("C3", "NC", "Capacitor_SMD:C_0805_2012Metric"),
        Part("N1", "Housing", "Injext_FP:DIN_rail_case_155x85", dnp=True),
    ],
)
def test_not_placed(part):
    r = Index(STOCK).find(part)
    assert (r.method, r.bin, r.found) == ("not_placed", "DNP", False)


def test_crystal_by_value():
    idx = Index([Entry("E01", "Y", "25MHz", "3225", "TSX3225-25MHz", "")])
    c = Part("Y1", "TSX3225-25MHz", "Crystal:Crystal_SMD_SeikoEpson_TSX3225-4Pin_3.2x2.5mm")
    r = idx.find(c)
    assert (r.method, r.bin) == ("mpn", "E01")


def test_different_package_reported_not_rejected():
    # R28: MPN of a 1206 on a 0805 footprint.
    idx = Index([Entry("A09", "R", "50", "1206", "FC1206K50R0FST0", "")])
    c = Part("R28", "50", "Resistor_SMD:R_0805_2012Metric", {"Ref_manufacturer": "FC1206K50R0FST0"})
    r = idx.find(c)
    assert r.bin == "A09"
    assert "package 0805 ≠ 1206" in r.warnings[0]
