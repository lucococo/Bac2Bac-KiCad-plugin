"""Offline tests of the Farnell client: made-up answers in the real format of the API (as seen
on fr.farnell.com in November 2026)."""

import io
import json
import urllib.error
import urllib.parse

import pytest

from bac2bac_kicad.farnell_api import (
    FarnellClient,
    FarnellError,
    Product,
    is_farnell_code,
    best_code,
    lookup_for_adding,
)

KEY = "SECRET-KEY-123"


def api_product(sku, mpn, brand, desc, stock=1000, minimum=10, reeling=False, attrs=(), price=0.02):
    return {
        "sku": sku,
        "displayName": f"{brand} - {mpn} - {desc}",
        "productStatus": "STOCKED",
        "translatedManufacturerPartNumber": mpn,
        "brandName": brand,
        "translatedMinimumOrderQuality": minimum,
        "reeling": reeling,
        "unitOfMeasure": "PIÈCE (FOURNIE EN BANDE DÉCOUPÉE)",
        "prices": [{"from": minimum, "to": 99, "cost": price}],
        "stock": {"level": stock},
        "attributes": [
            {"attributeLabel": l, "attributeValue": v, **({"attributeUnit": u} if u else {})}
            for l, v, u in attrs
        ]
        + [{"attributeLabel": "tariffCode", "attributeValue": "85332100"}],
    }


R10K = [("Résistance", "10", "kohm"), ("Type de boîtier de résistance", "0805 [2012 Metric]", None)]
RESISTORS = [
    api_product("9237755RL", "RC0805FR-0710KL", "YAGEO", "Résistance à puce CMS, 10 kohm", minimum=500, reeling=True, attrs=R10K),
    api_product("9237755", "RC0805FR-0710KL", "YAGEO", "Résistance à puce CMS, 10 kohm", attrs=R10K),
    api_product("2421936", "RC0805FR-0710KL", "YAGEO", "Résistance à puce CMS, 10 kohm", minimum=5000, attrs=R10K),
    api_product("2502671", "WR08X1002FTL", "MULTICOMP PRO", "Résistance à puce CMS, 10 kohm", attrs=R10K),
]
C100N = api_product(
    "1828921", "GRM188R72A104KA35D", "MURATA", "Condensateur céramique multicouche CMS, 0.1 µF",
    attrs=[("Capacité", "0.1", "µF"), ("Boîtier de condensateur", "0603 [Métrique 1608]", None)],
)
LOGIC = api_product(
    "3119607", "SN74LVC1G17DBVRG4", "TEXAS INSTRUMENTS", "Buffer, 74LVC1G17",
    attrs=[("Type de boîtier CI logique", "SOT-23", None), ("Nbre de broches", "5", "Broche(s)")],
)
INDUCTOR = api_product(
    "3471301", "LQH32MN100K23L", "MURATA", "Inductance CMS, 10 µH",
    attrs=[("Boîtier d'inductance", "1210 [Métrique 3225]", None),
           ("Boîtier Inducteur de Puissance", "3.2mm x 2.5mm x 2mm", None),
           ("Inductance", "10", "µH")],
)
MOSFET = api_product(
    "2323154", "BSS138", "ONSEMI", "MOSFET de puissance, Canal N, 50 V, 220 mA, 3.5 ohm, SOT-23",
    attrs=[("Résistance Drain-Source à l'état-ON", "3.5", "ohm"), ("Type de boîtier de transistor", "SOT-23", None),
           ("Nbre de broches", "3", "Broche(s)")],
)


class FakeApi:
    """Replaces urllib.request.urlopen; answers depending on the search term."""

    def __init__(self, answers, error=None):
        self.answers = answers  # term -> list of products
        self.error = error
        self.calls = []

    def __call__(self, url, timeout=None):
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.calls.append(params)
        if self.error:
            raise self.error
        term = params["term"]
        root = "premierFarnellPartNumberReturn" if term.startswith("id:") else "manufacturerPartNumberSearchReturn"
        products = self.answers.get(term, [])
        body = {root: {"numberOfResults": len(products), "products": products}}
        return io.BytesIO(json.dumps(body).encode("utf-8"))


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr("bac2bac_kicad.farnell_api.MIN_INTERVAL", 0)


def client(api, tmp_path=None, key=KEY):
    cache = tmp_path / "cache.json" if tmp_path else None
    return FarnellClient(key, "fr.farnell.com", cache=cache, open_url=api)


# --- Product ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, type_, value, package",
    [
        (RESISTORS[1], "R", "10kohm", "0805"),
        (C100N, "C", "0.1µF", "0603"),
        (LOGIC, "U", "", "SOT-23-5"),
        (INDUCTOR, "L", "10µH", "1210"),
        (MOSFET, "Q", "", "SOT-23"),
    ],
)
def test_type_value_package_from_the_api(raw, type_, value, package):
    p = Product.from_api(raw)
    assert (p.type, p.value, p.package) == (type_, value, package)


def test_best_code_cut_tape_small_minimum():
    products = [Product.from_api(p) for p in RESISTORS[:3]]
    assert best_code(products).sku == "9237755"


def test_best_code_prefers_available_stock():
    no_stock = api_product("111111", "X", "A", "Résistance", stock=0, minimum=1)
    in_stock = api_product("222222", "X", "A", "Résistance", stock=50, minimum=100)
    assert best_code([Product.from_api(no_stock), Product.from_api(in_stock)]).sku == "222222"


@pytest.mark.parametrize("text, expected", [("1828921", True), ("9237755RL", True), ("12345", False),
                                            ("RC0805FR-0710KL", False), ("885012207098", False)])
def test_is_farnell_code(text, expected):
    assert is_farnell_code(text) is expected


# --- Client ----------------------------------------------------------------------------


def test_request_sent():
    api = FakeApi({"id:1828921": [C100N]})
    p = client(api).by_code("1828921")
    assert p.mpn == "GRM188R72A104KA35D"
    params = api.calls[0]
    assert params["storeInfo.id"] == "fr.farnell.com"
    assert params["callInfo.responseDataFormat"] == "json"
    assert params["resultsSettings.responseGroup"] == "large"
    assert params["callInfo.apiKey"] == KEY


def test_exact_mpn_first_and_code_chosen():
    api = FakeApi({"manuPartNum:RC0805FR-0710KL": [RESISTORS[3]] + RESISTORS[:3]})
    c = client(api)
    assert [p.mpn for p in c.by_mpn("RC0805FR-0710KL")][-1] == "WR08X1002FTL"
    assert c.code_for_mpn("rc0805fr-0710kl").sku == "9237755"


def test_code_for_mpn_without_an_exact_one():
    api = FakeApi({"manuPartNum:SN74LVC1G17DBVR": [LOGIC]})
    assert client(api).code_for_mpn("SN74LVC1G17DBVR") is None


def test_cache_avoids_a_second_call_and_works_offline(tmp_path):
    api = FakeApi({"id:1828921": [C100N]})
    client(api, tmp_path).by_code("1828921")
    client(api, tmp_path).by_code("1828921")
    assert len(api.calls) == 1

    content = (tmp_path / "cache.json").read_text(encoding="utf-8")
    assert KEY not in content

    offline = FakeApi({}, error=urllib.error.URLError("no network"))
    assert client(offline, tmp_path).by_code("1828921", force=True).sku == "1828921"


def test_check_code_refreshes_an_old_cache(tmp_path):
    outdated = dict(C100N, productStatus="NO_LONGER_MANUFACTURED")
    api = FakeApi({"id:1828921": [C100N]})
    c = client(api, tmp_path)
    assert c.check_code("1828921").available
    assert c.check_code("1828921").available and len(api.calls) == 1  # recent cache

    # Cache more than 7 days old: a new call sees that the code is outdated.
    cache = json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))
    for v in cache.values():
        v["date"] = "2020-01-01"
    (tmp_path / "cache.json").write_text(json.dumps(cache), encoding="utf-8")
    api = FakeApi({"id:1828921": [outdated]})
    assert not client(api, tmp_path).check_code("1828921").available
    assert len(api.calls) == 1

    # Offline: the old cache is used anyway.
    (tmp_path / "cache.json").write_text(json.dumps(cache), encoding="utf-8")
    offline = FakeApi({}, error=urllib.error.URLError("no network"))
    assert client(offline, tmp_path).check_code("1828921").sku == "1828921"


def test_check_code_that_is_not_farnell():
    api = FakeApi({})
    assert client(api).check_code("262-2220") is None  # RS code
    assert client(api).check_code("71-FC1206K50R0FST0") is None  # Mouser code
    assert api.calls == []


def test_offline_without_cache():
    api = FakeApi({}, error=urllib.error.URLError(f"failed with {KEY}"))
    with pytest.raises(FarnellError) as exc:
        client(api).by_code("1828921")
    assert KEY not in str(exc.value)


def test_key_refused():
    error = urllib.error.HTTPError("https://api", 403, "Forbidden", {}, io.BytesIO(b""))
    with pytest.raises(FarnellError, match="API key refused"):
        client(FakeApi({}, error=error)).by_mpn("BSS138")


def test_without_key():
    api = FakeApi({})
    with pytest.raises(FarnellError, match="no Farnell API key"):
        client(api, key="").by_code("1828921")
    assert api.calls == []


def test_damaged_cache_ignored(tmp_path):
    (tmp_path / "cache.json").write_text("{not json", encoding="utf-8")
    api = FakeApi({"id:1828921": [C100N]})
    assert client(api, tmp_path).by_code("1828921").sku == "1828921"


def test_cache_of_version_1_0_is_asked_again(tmp_path):
    old = {"fr.farnell.com|ID:1828921": {"date": "2099-01-01", "produits": [{"sku": "1828921", "statut": ""}]}}
    (tmp_path / "cache.json").write_text(json.dumps(old), encoding="utf-8")
    api = FakeApi({"id:1828921": [C100N]})
    assert client(api, tmp_path).by_code("1828921").sku == "1828921" and len(api.calls) == 1


# --- Lookup for add_parts.py -----------------------------------------------------------


def test_lookup_for_adding():
    api = FakeApi({
        "id:1828921": [C100N],
        "manuPartNum:RC0805FR-0710KL": RESISTORS,
        "manuPartNum:SN74LVC1G17DBVR": [LOGIC],
        "manuPartNum:W5500": [],
    })
    lookup = lookup_for_adding(client(api))

    info = lookup("1828921")
    assert (info["farnell"], info["type"], info["package"]) == ("1828921", "C", "0603")

    info = lookup("RC0805FR-0710KL")
    assert (info["farnell"], info["value"]) == ("9237755", "10kohm")

    close = lookup("SN74LVC1G17DBVR")  # no exact one: list of choices
    assert isinstance(close, list) and close[0]["mpn"] == "SN74LVC1G17DBVRG4"

    assert lookup("W5500") is None
