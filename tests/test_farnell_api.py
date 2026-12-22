"""Tests hors ligne du client Farnell : réponses simulées au format réel de l'API (relevé
sur fr.farnell.com en novembre 2026)."""

import io
import json
import urllib.error
import urllib.parse

import pytest

from bac2bac_kicad.farnell_api import (
    ClientFarnell,
    FarnellErreur,
    Produit,
    est_code_farnell,
    meilleur_code,
    recherche_pour_ajout,
)

CLE = "CLE-SECRETE-123"


def produit_api(sku, mpn, marque, desc, stock=1000, minimum=10, reeling=False, attrs=(), prix=0.02):
    return {
        "sku": sku,
        "displayName": f"{marque} - {mpn} - {desc}",
        "productStatus": "STOCKED",
        "translatedManufacturerPartNumber": mpn,
        "brandName": marque,
        "translatedMinimumOrderQuality": minimum,
        "reeling": reeling,
        "unitOfMeasure": "PIÈCE (FOURNIE EN BANDE DÉCOUPÉE)",
        "prices": [{"from": minimum, "to": 99, "cost": prix}],
        "stock": {"level": stock},
        "attributes": [
            {"attributeLabel": l, "attributeValue": v, **({"attributeUnit": u} if u else {})}
            for l, v, u in attrs
        ]
        + [{"attributeLabel": "tariffCode", "attributeValue": "85332100"}],
    }


R10K = [("Résistance", "10", "kohm"), ("Type de boîtier de résistance", "0805 [2012 Metric]", None)]
RESISTANCES = [
    produit_api("9237755RL", "RC0805FR-0710KL", "YAGEO", "Résistance à puce CMS, 10 kohm", minimum=500, reeling=True, attrs=R10K),
    produit_api("9237755", "RC0805FR-0710KL", "YAGEO", "Résistance à puce CMS, 10 kohm", attrs=R10K),
    produit_api("2421936", "RC0805FR-0710KL", "YAGEO", "Résistance à puce CMS, 10 kohm", minimum=5000, attrs=R10K),
    produit_api("2502671", "WR08X1002FTL", "MULTICOMP PRO", "Résistance à puce CMS, 10 kohm", attrs=R10K),
]
C100N = produit_api(
    "1828921", "GRM188R72A104KA35D", "MURATA", "Condensateur céramique multicouche CMS, 0.1 µF",
    attrs=[("Capacité", "0.1", "µF"), ("Boîtier de condensateur", "0603 [Métrique 1608]", None)],
)
LOGIQUE = produit_api(
    "3119607", "SN74LVC1G17DBVRG4", "TEXAS INSTRUMENTS", "Buffer, 74LVC1G17",
    attrs=[("Type de boîtier CI logique", "SOT-23", None), ("Nbre de broches", "5", "Broche(s)")],
)
SELF = produit_api(
    "3471301", "LQH32MN100K23L", "MURATA", "Inductance CMS, 10 µH",
    attrs=[("Boîtier d'inductance", "1210 [Métrique 3225]", None),
           ("Boîtier Inducteur de Puissance", "3.2mm x 2.5mm x 2mm", None),
           ("Inductance", "10", "µH")],
)
MOSFET = produit_api(
    "2323154", "BSS138", "ONSEMI", "MOSFET de puissance, Canal N, 50 V, 220 mA, 3.5 ohm, SOT-23",
    attrs=[("Résistance Drain-Source à l'état-ON", "3.5", "ohm"), ("Type de boîtier de transistor", "SOT-23", None),
           ("Nbre de broches", "3", "Broche(s)")],
)


class FausseApi:
    """Remplace urllib.request.urlopen ; répond selon le terme recherché."""

    def __init__(self, reponses, erreur=None):
        self.reponses = reponses  # terme -> liste de produits
        self.erreur = erreur
        self.appels = []

    def __call__(self, url, timeout=None):
        params = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.appels.append(params)
        if self.erreur:
            raise self.erreur
        terme = params["term"]
        racine = "premierFarnellPartNumberReturn" if terme.startswith("id:") else "manufacturerPartNumberSearchReturn"
        produits = self.reponses.get(terme, [])
        corps = {racine: {"numberOfResults": len(produits), "products": produits}}
        return io.BytesIO(json.dumps(corps).encode("utf-8"))


@pytest.fixture(autouse=True)
def sans_attente(monkeypatch):
    monkeypatch.setattr("bac2bac_kicad.farnell_api.INTERVALLE_MIN", 0)


def client(api, tmp_path=None, cle=CLE):
    cache = tmp_path / "cache.json" if tmp_path else None
    return ClientFarnell(cle, "fr.farnell.com", cache=cache, ouvrir=api)


# --- Produit ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "brut, type_, valeur, boitier",
    [
        (RESISTANCES[1], "R", "10kohm", "0805"),
        (C100N, "C", "0.1µF", "0603"),
        (LOGIQUE, "U", "", "SOT-23-5"),
        (SELF, "L", "10µH", "1210"),
        (MOSFET, "Q", "", "SOT-23"),
    ],
)
def test_extraction_type_valeur_boitier(brut, type_, valeur, boitier):
    p = Produit.depuis_api(brut)
    assert (p.type, p.valeur, p.boitier) == (type_, valeur, boitier)


def test_meilleur_code_bande_decoupee_petit_minimum():
    produits = [Produit.depuis_api(p) for p in RESISTANCES[:3]]
    assert meilleur_code(produits).sku == "9237755"


def test_meilleur_code_prefere_le_stock():
    sans_stock = produit_api("111111", "X", "A", "Résistance", stock=0, minimum=1)
    en_stock = produit_api("222222", "X", "A", "Résistance", stock=50, minimum=100)
    assert meilleur_code([Produit.depuis_api(sans_stock), Produit.depuis_api(en_stock)]).sku == "222222"


@pytest.mark.parametrize("texte, attendu", [("1828921", True), ("9237755RL", True), ("12345", False),
                                            ("RC0805FR-0710KL", False), ("885012207098", False)])
def test_est_code_farnell(texte, attendu):
    assert est_code_farnell(texte) is attendu


# --- Client ----------------------------------------------------------------------------


def test_requete_envoyee():
    api = FausseApi({"id:1828921": [C100N]})
    p = client(api).par_code("1828921")
    assert p.mpn == "GRM188R72A104KA35D"
    params = api.appels[0]
    assert params["storeInfo.id"] == "fr.farnell.com"
    assert params["callInfo.responseDataFormat"] == "json"
    assert params["resultsSettings.responseGroup"] == "large"
    assert params["callInfo.apiKey"] == CLE


def test_mpn_exact_en_premier_et_code_choisi():
    api = FausseApi({"manuPartNum:RC0805FR-0710KL": [RESISTANCES[3]] + RESISTANCES[:3]})
    c = client(api)
    assert [p.mpn for p in c.par_mpn("RC0805FR-0710KL")][-1] == "WR08X1002FTL"
    assert c.code_pour_mpn("rc0805fr-0710kl").sku == "9237755"


def test_code_pour_mpn_sans_exact():
    api = FausseApi({"manuPartNum:SN74LVC1G17DBVR": [LOGIQUE]})
    assert client(api).code_pour_mpn("SN74LVC1G17DBVR") is None


def test_cache_evite_un_second_appel_et_sert_hors_ligne(tmp_path):
    api = FausseApi({"id:1828921": [C100N]})
    client(api, tmp_path).par_code("1828921")
    client(api, tmp_path).par_code("1828921")
    assert len(api.appels) == 1

    contenu = (tmp_path / "cache.json").read_text(encoding="utf-8")
    assert CLE not in contenu

    hors_ligne = FausseApi({}, erreur=urllib.error.URLError("pas de réseau"))
    assert client(hors_ligne, tmp_path).par_code("1828921", forcer=True).sku == "1828921"


def test_verifier_code_rafraichit_un_cache_ancien(tmp_path):
    perime = dict(C100N, productStatus="NO_LONGER_MANUFACTURED")
    api = FausseApi({"id:1828921": [C100N]})
    c = client(api, tmp_path)
    assert c.verifier_code("1828921").vivant
    assert c.verifier_code("1828921").vivant and len(api.appels) == 1  # cache récent

    # Cache vieux de plus de 7 jours : nouvel appel, qui voit le code périmé.
    cache = json.loads((tmp_path / "cache.json").read_text(encoding="utf-8"))
    for v in cache.values():
        v["date"] = "2020-01-01"
    (tmp_path / "cache.json").write_text(json.dumps(cache), encoding="utf-8")
    api = FausseApi({"id:1828921": [perime]})
    assert not client(api, tmp_path).verifier_code("1828921").vivant
    assert len(api.appels) == 1

    # Hors ligne : le cache ancien sert quand même.
    (tmp_path / "cache.json").write_text(json.dumps(cache), encoding="utf-8")
    hors_ligne = FausseApi({}, erreur=urllib.error.URLError("pas de réseau"))
    assert client(hors_ligne, tmp_path).verifier_code("1828921").sku == "1828921"


def test_verifier_code_qui_n_est_pas_farnell():
    api = FausseApi({})
    assert client(api).verifier_code("262-2220") is None  # code RS
    assert client(api).verifier_code("71-FC1206K50R0FST0") is None  # code Mouser
    assert api.appels == []


def test_hors_ligne_sans_cache():
    api = FausseApi({}, erreur=urllib.error.URLError(f"échec avec {CLE}"))
    with pytest.raises(FarnellErreur) as exc:
        client(api).par_code("1828921")
    assert CLE not in str(exc.value)


def test_cle_refusee():
    erreur = urllib.error.HTTPError("https://api", 403, "Forbidden", {}, io.BytesIO(b""))
    with pytest.raises(FarnellErreur, match="API key refused"):
        client(FausseApi({}, erreur=erreur)).par_mpn("BSS138")


def test_sans_cle():
    api = FausseApi({})
    with pytest.raises(FarnellErreur, match="no Farnell API key"):
        client(api, cle="").par_code("1828921")
    assert api.appels == []


def test_cache_corrompu_ignore(tmp_path):
    (tmp_path / "cache.json").write_text("{pas du json", encoding="utf-8")
    api = FausseApi({"id:1828921": [C100N]})
    assert client(api, tmp_path).par_code("1828921").sku == "1828921"


# --- Recherche pour ajout.py -----------------------------------------------------------


def test_recherche_pour_ajout():
    api = FausseApi({
        "id:1828921": [C100N],
        "manuPartNum:RC0805FR-0710KL": RESISTANCES,
        "manuPartNum:SN74LVC1G17DBVR": [LOGIQUE],
        "manuPartNum:W5500": [],
    })
    rechercher = recherche_pour_ajout(client(api))

    infos = rechercher("1828921")
    assert (infos["farnell"], infos["type"], infos["boitier"]) == ("1828921", "C", "0603")

    infos = rechercher("RC0805FR-0710KL")
    assert (infos["farnell"], infos["valeur"]) == ("9237755", "10kohm")

    proches = rechercher("SN74LVC1G17DBVR")  # pas d'exact : liste de choix
    assert isinstance(proches, list) and proches[0]["mpn"] == "SN74LVC1G17DBVRG4"

    assert rechercher("W5500") is None
