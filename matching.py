"""Normalisation des valeurs et des boîtiers, recherche des composants dans l'inventaire.

Module en pur Python (bibliothèque standard uniquement, aucune dépendance à KiCad) :
il doit tourner avec le Python embarqué de KiCad et rester testable avec pytest.

Ordre de recherche d'un composant :
1. le MPN (champ « MPN » de l'empreinte, ou « Value » pour les composants non passifs) ;
2. le code Farnell ;
3. le triplet type + valeur normalisée + boîtier ;
4. pour un composant non passif, le type + la valeur, sur les lignes de bacs.csv sans boîtier.

L'application Bac2Bac applique les mêmes règles (renderer/matching.js). Les cas communs aux deux
sont dans tests/matching_cases.json (test/matching_cases.json dans l'application) : modifier les
règles et les cas des deux côtés à la fois.

Critères complémentaires (colonnes facultatives de bacs.csv : tension, tolerance, technologie,
puissance) : parmi les lignes du triplet, seules celles compatibles avec ce que demande le
composant sont retenues (tension et puissance au moins égales, tolérance au plus égale,
technologie identique). Un critère vide, d'un côté ou de l'autre, n'écarte rien.
"""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Mapping, Optional, Tuple

# --------------------------------------------------------------------------------------
# Constantes
# --------------------------------------------------------------------------------------

#: Types dont la valeur est une grandeur physique, comparée numériquement (4k7 == 4.7k).
TYPES_PASSIFS = frozenset({"R", "C", "L", "FB", "Y", "RN", "CN"})

#: Préfixes de référence équivalents.
ALIAS_TYPES = {"IC": "U"}

#: Noms de champs acceptés pour le MPN (comparaison insensible à la casse).
#: Tous sont essayés, dans cet ordre (certains symboles en ont plusieurs, différents).
CHAMPS_MPN = (
    "MPN",
    "Manufacturer Part Number",
    "Manufacturer_Part_Number",
    "Ref_manufacturer",
    "Ref_manfacturer",  # faute de frappe présente dans des symboles existants
    "Mfr PN",
    "MFR_PN",
    "PartNumber",
    "Part Number",
)

#: Emplacement des composants hors servante (connecteurs…) : le bac de fabrication de la carte.
BAC_HORS_SERVANTE = "CARTE"

#: Valeurs signifiant « non monté ».
VALEURS_NON_MONTE = frozenset({"DNP", "DNF", "DNI", "NC", "N/C", "NP", "NM", "NOPOP"})

#: Types considérés comme équivalents lors du contrôle de cohérence d'un MPN.
_TYPES_EQUIVALENTS = {"LED": "D"}

#: Noms de champs acceptés pour le code commande Farnell.
CHAMPS_FARNELL = (
    "Farnell",
    "Farnell PN",
    "Farnell_PN",
    "Farnell Ref",
    "Farnell_Ref",
    "Code Farnell",
    "Supplier_Ref",  # même rôle que Farnell (insensible à la casse : supplier_ref…)
    "Supplier Ref",
    "Ref_supplier",
)

#: Champs KiCad lus pour les critères complémentaires (insensible à la casse, dans l'ordre).
CHAMPS_TENSION = ("Tension", "Voltage", "Voltage Rating", "Rated Voltage", "Tension nominale")
CHAMPS_TOLERANCE = ("Tolérance", "Tolerance", "Tol")
CHAMPS_TECHNOLOGIE = ("Technologie", "Technology", "Diélectrique", "Dielectrique", "Dielectric")
CHAMPS_PUISSANCE = ("Puissance", "Power", "Power Rating", "Wattage")

#: Noms des critères complémentaires (= colonnes facultatives de bacs.csv).
CRITERES = ("tension", "tolerance", "technologie", "puissance")

#: Technologies équivalentes (forme normalisée -> forme retenue).
ALIAS_TECHNOLOGIES = {
    "NP0": "C0G",
    "NPO": "C0G",
    "COG": "C0G",
    "COUCHEEPAISSE": "THICKFILM",
    "FILMEPAIS": "THICKFILM",
    "COUCHEMINCE": "THINFILM",
    "FILMMINCE": "THINFILM",
}

#: Diélectrique de condensateur céramique écrit dans la valeur (« 100n X7R »).
_RE_DIELECTRIQUE = re.compile(r"(?<![A-Za-z0-9])(C0G|NP0|NPO|X[5-8][RSTP]|Y5V|Z5U|U2J)(?![A-Za-z0-9])", re.I)

#: Préfixes d'empreinte KiCad à ignorer avant le boîtier (« C_0603… », « D_SOD-123 »…).
_PREFIXES_EMPREINTE = frozenset(
    {"R", "C", "L", "D", "LED", "CP", "F", "FB", "FUSE", "CRYSTAL", "SMD"}
)

#: Boîtiers équivalents (forme longue -> forme courante).
ALIAS_BOITIERS = {
    "SOT-23-3": "SOT-23",
    "SOT-223-3": "SOT-223",
}

_MULTIPLICATEURS = {
    "p": 1e-12,
    "n": 1e-9,
    "u": 1e-6,
    "m": 1e-3,  # minuscule = milli
    "M": 1e6,  # majuscule = méga
    "meg": 1e6,
    "k": 1e3,
    "g": 1e9,
    "r": 1.0,
    "": 1.0,
}

# Nombre, multiplicateur optionnel, chiffres après le multiplicateur (4k7, 2R2), unité optionnelle,
# puis fin de chaîne ou séparateur (« 100n/50V », « 10uF 25V », « 10k 1% »).
# Pas de re.IGNORECASE : « m » (milli) et « M » (méga) doivent rester distincts.
_RE_VALEUR = re.compile(
    r"""
    ^(?P<ent>\d+)(?:\.(?P<dec>\d+))?
    \s*
    (?P<mult>[Mm][Ee][Gg]|[pPnNuUmkKMgGrR])?
    (?P<suite>\d{1,3})?
    \s*
    (?P<unite>[Oo][Hh][Mm][Ss]?|Ω|[Hh][Zz]|[Ff]|[Hh])?
    (?=$|[\s/_;@(±%-])
    """,
    re.VERBOSE,
)

_RE_EP = re.compile(r"-\d*EP$")  # « QFN-32-1EP » -> « QFN-32 »


# --------------------------------------------------------------------------------------
# Normalisation
# --------------------------------------------------------------------------------------


def parse_valeur(texte: Optional[str]) -> Optional[float]:
    """Convertit une valeur de composant en nombre SI, ou None si ce n'est pas une grandeur.

    >>> parse_valeur("4k7"), parse_valeur("100 nF"), parse_valeur("2R2"), parse_valeur("1M")
    (4700.0, 1e-07, 2.2, 1000000.0)
    """
    if not texte:
        return None
    s = texte.strip().replace("µ", "u").replace("μ", "u")
    s = re.sub(r"(\d),(\d)", r"\1.\2", s)  # virgule décimale : « 4,7k »
    m = _RE_VALEUR.match(s)
    if not m:
        return None
    ent, dec, mult, suite = m.group("ent", "dec", "mult", "suite")
    if dec and suite:  # « 4.7k5 » : ambigu
        return None
    mult = mult or ""
    cle = mult if mult in ("M",) else mult.lower()
    facteur = _MULTIPLICATEURS[cle]
    return float(f"{ent}.{dec or suite or 0}") * facteur


def _arrondi(v: float) -> float:
    """Arrondi à 6 chiffres significatifs pour comparer 0.1u et 100n sans souci de flottants."""
    return float(f"{v:.6g}")


def normaliser_type(ref_ou_type: Optional[str]) -> str:
    """« R12 » -> « R », « LED3 » -> « LED », « IC1 » -> « U », « c » -> « C »."""
    if not ref_ou_type:
        return ""
    m = re.match(r"[A-Za-z]+", ref_ou_type.strip())
    if not m:
        return ""
    t = m.group(0).upper()
    return ALIAS_TYPES.get(t, t)


def cle_valeur(texte: Optional[str], type_: str) -> Tuple[str, object]:
    """Clé de comparaison d'une valeur.

    Pour les passifs, la valeur numérique arrondie (« 4k7 » et « 4.7k » donnent la même clé) ;
    sinon, ou si la valeur n'est pas lisible, le texte en majuscules sans espaces.
    """
    texte = (texte or "").strip()
    if normaliser_type(type_) in TYPES_PASSIFS:
        v = parse_valeur(texte)
        if v is not None:
            return ("num", _arrondi(v))
    return ("txt", re.sub(r"\s+", "", texte).upper())


def normaliser_boitier(texte: Optional[str]) -> str:
    """Extrait le boîtier d'un nom d'empreinte KiCad (idempotent).

    « Capacitor_SMD:C_0603_1608Metric » -> « 0603 »,
    « Package_QFP:LQFP-48_7x7mm_P0.5mm » -> « LQFP-48 », « 0603 » -> « 0603 ».
    """
    if not texte:
        return ""
    nom = texte.strip().rsplit(":", 1)[-1]  # retire la bibliothèque
    jetons = [j for j in nom.split("_") if j]
    while len(jetons) > 1 and jetons[0].upper() in _PREFIXES_EMPREINTE:
        jetons.pop(0)
    if not jetons:
        return ""
    premier = jetons[0]
    if re.fullmatch(r"\d{4}", premier):  # taille impériale 0402, 0603, 0805, 1206…
        return premier
    if not re.search(r"\d", premier) and len(jetons) > 1:  # « Elec_6.3x5.4 », « Axial_DIN0207 »
        premier = f"{premier}_{jetons[1]}"
    boitier = _RE_EP.sub("", premier.upper())
    # Nom IPC-7351 d'un SOT-23 (pas de 0,95 mm) : « SOT95P280X90-5N » -> « SOT-23-5 ».
    m = re.fullmatch(r"SOT95P\d+X\d+-(\d)N", boitier)
    if m:
        boitier = "SOT-23" if m.group(1) == "3" else f"SOT-23-{m.group(1)}"
    return ALIAS_BOITIERS.get(boitier, boitier)


# --- Critères complémentaires ---------------------------------------------------------

_NOMBRE = r"(?P<ent>\d+)(?:[.,](?P<dec>\d+))?"
_AVANT = r"(?<![A-Za-z0-9.])(?<!\d,)"  # pas collé à un mot : « TP5V » n'est pas une tension
_MULT_CRITERE = {"": 1.0, "m": 1e-3, "k": 1e3, "K": 1e3}


def _nombre_seul(texte: str) -> Optional[float]:
    m = re.fullmatch(r"\s*[±+]?\s*(\d+(?:[.,]\d+)?)\s*", texte)
    return float(m.group(1).replace(",", ".")) if m else None


def _parse_grandeur(texte: Optional[str], unite: str, nu: bool) -> Optional[float]:
    """Première grandeur « nombre [m|k] unité » du texte (« 6V3 » = 6,3 V).

    `nu` : un nombre seul est accepté (champ dédié : « 50 » dans la colonne tension).
    """
    if not texte:
        return None
    if nu:
        v = _nombre_seul(texte)
        if v is not None:
            return v
    m = re.search(
        rf"{_AVANT}{_NOMBRE}\s*(?P<mult>[mkK]?){unite}(?P<suite>\d*)(?![A-Za-z0-9])", texte
    )
    if not m:
        return None
    ent, dec, mult, suite = m.group("ent", "dec", "mult", "suite")
    if dec and suite:
        return None
    return float(f"{ent}.{dec or suite or 0}") * _MULT_CRITERE[mult]


def parse_tension(texte: Optional[str], nu: bool = True) -> Optional[float]:
    """Tension en volts : « 50V », « 50 VDC », « 6V3 », « 2.5kV », « 50 » (si `nu`)."""
    return _parse_grandeur(texte, r"[Vv](?:DC|AC|dc|ac)?", nu)


def parse_puissance(texte: Optional[str], nu: bool = True) -> Optional[float]:
    """Puissance en watts : « 0.25W », « 250mW », « 1/4W », « 0.25 » (si `nu`)."""
    if texte:
        m = re.search(rf"{_AVANT}(\d+)\s*/\s*(\d+)\s*[Ww](?![A-Za-z])", texte)
        if m and int(m.group(2)):
            return int(m.group(1)) / int(m.group(2))
    return _parse_grandeur(texte, r"[Ww]", nu)


def parse_tolerance(texte: Optional[str], nu: bool = True) -> Optional[float]:
    """Tolérance en % : « 1% », « ±0.1 % », « 5 » (si `nu`)."""
    if not texte:
        return None
    if nu:
        v = _nombre_seul(texte)
        if v is not None:
            return v
    m = re.search(rf"{_AVANT}(\d+(?:[.,]\d+)?)\s*%", texte)
    return float(m.group(1).replace(",", ".")) if m else None


def normaliser_technologie(texte: Optional[str]) -> str:
    """Clé de comparaison : « x7r » -> « X7R », « NP0 » -> « C0G », « Thick film » -> « THICKFILM »."""
    t = unicodedata.normalize("NFKD", (texte or "").strip().upper())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\(.*?\)", "", t)  # « Film épais (Double Face) »
    t = re.sub(r"[\s_\-/]+", "", t)
    return ALIAS_TECHNOLOGIES.get(t, t)


def _g(v: float) -> str:
    return f"{_arrondi(v):g}"


def formater_critere(nom: str, texte: Optional[str]) -> str:
    """Écriture canonique d'un critère pour bacs.csv : « 50 V » -> « 50V », « ±1 % » -> « 1% »,
    « 1/4W » -> « 0.25W », « np0 » -> « C0G ». Texte illisible : inchangé (sans espaces autour)."""
    texte = (texte or "").strip()
    if not texte:
        return ""
    if nom == "technologie":
        if _RE_DIELECTRIQUE.fullmatch(texte):
            return normaliser_technologie(texte)
        return texte
    parse, unite = {
        "tension": (parse_tension, "V"),
        "tolerance": (parse_tolerance, "%"),
        "puissance": (parse_puissance, "W"),
    }[nom]
    v = parse(texte)
    return f"{_g(v)}{unite}" if v is not None else texte


@dataclass(frozen=True)
class Criteres:
    """Critères complémentaires normalisés (None / "" = non précisé)."""

    tension: Optional[float] = None  # V
    tolerance: Optional[float] = None  # %
    technologie: str = ""  # clé normalisée (X7R, C0G, THICKFILM…)
    puissance: Optional[float] = None  # W

    @classmethod
    def depuis_textes(cls, tension="", tolerance="", technologie="", puissance="") -> "Criteres":
        return cls(
            tension=_arrondi_ou_none(parse_tension(tension)),
            tolerance=_arrondi_ou_none(parse_tolerance(tolerance)),
            technologie=normaliser_technologie(technologie),
            puissance=_arrondi_ou_none(parse_puissance(puissance)),
        )

    def __bool__(self) -> bool:
        return any(getattr(self, n) for n in CRITERES)

    def texte(self) -> str:
        """« 50V 10% X7R 0.25W » (critères précisés seulement)."""
        morceaux = [
            self.tension and f"{_g(self.tension)}V",
            self.tolerance and f"{_g(self.tolerance)}%",
            self.technologie,
            self.puissance and f"{_g(self.puissance)}W",
        ]
        return " ".join(m for m in morceaux if m)

    def ecarts(self, offre: "Criteres") -> List[str]:
        """Ce qui rend `offre` (ligne d'inventaire, produit) inutilisable pour cette demande."""
        pb = []
        if self.tension and offre.tension and offre.tension < self.tension:
            pb.append(f"tension {_g(offre.tension)}V < {_g(self.tension)}V")
        if self.tolerance and offre.tolerance and offre.tolerance > self.tolerance:
            pb.append(f"tolérance {_g(offre.tolerance)}% > {_g(self.tolerance)}%")
        if self.puissance and offre.puissance and offre.puissance < self.puissance:
            pb.append(f"puissance {_g(offre.puissance)}W < {_g(self.puissance)}W")
        if self.technologie and offre.technologie and offre.technologie != self.technologie:
            pb.append(f"technologie {offre.technologie} ≠ {self.technologie}")
        return pb

    def rang(self, offre: "Criteres") -> Tuple[int, int]:
        """Classement des offres compatibles : critères demandés confirmés d'abord, puis
        valeurs exactes avant les valeurs surdimensionnées (50V pour 16V demandés)."""
        inconnus = sum(1 for n in CRITERES if getattr(self, n) and not getattr(offre, n))
        surdim = sum(
            1
            for n in ("tension", "tolerance", "puissance")
            if getattr(self, n) and getattr(offre, n) and getattr(offre, n) != getattr(self, n)
        )
        return inconnus, surdim


def _arrondi_ou_none(v: Optional[float]) -> Optional[float]:
    return _arrondi(v) if v is not None else None


def normaliser_mpn(texte: Optional[str]) -> str:
    """MPN comparable : majuscules, sans espaces."""
    return re.sub(r"\s+", "", texte or "").upper()


def lire_champs(champs: Mapping[str, str], noms: Iterable[str]) -> List[str]:
    """Valeurs non vides et distinctes des champs `noms`, dans l'ordre, insensible à la casse."""
    index = {k.strip().lower(): v for k, v in champs.items()}
    valeurs: List[str] = []
    for nom in noms:
        v = (index.get(nom.lower()) or "").strip()
        if v and v not in ("~", "-") and v not in valeurs:
            valeurs.append(v)
    return valeurs


def lire_champ(champs: Mapping[str, str], noms: Iterable[str]) -> str:
    """Premier champ non vide parmi `noms`, insensible à la casse."""
    valeurs = lire_champs(champs, noms)
    return valeurs[0] if valeurs else ""


# --------------------------------------------------------------------------------------
# Modèle
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entree:
    """Une ligne de bacs.csv."""

    bac: str
    type: str = ""
    valeur: str = ""
    boitier: str = ""
    mpn: str = ""
    farnell: str = ""
    ligne: int = 0  # numéro de ligne dans le CSV, pour les messages
    tension: str = ""
    tolerance: str = ""
    technologie: str = ""
    puissance: str = ""

    @property
    def criteres(self) -> Criteres:
        return Criteres.depuis_textes(self.tension, self.tolerance, self.technologie, self.puissance)


@dataclass
class Composant:
    """Un composant lu dans le PCB (fourni par kicad_adapter)."""

    ref: str
    valeur: str = ""
    empreinte: str = ""
    champs: Dict[str, str] = field(default_factory=dict)
    dnp: bool = False  # attribut KiCad « dnp » ou « exclude_from_bom »

    @property
    def non_monte(self) -> bool:
        return self.dnp or self.valeur.strip().upper() in VALEURS_NON_MONTE

    @property
    def type(self) -> str:
        return normaliser_type(self.ref)

    @property
    def boitier(self) -> str:
        return normaliser_boitier(self.empreinte)

    @property
    def mpn(self) -> str:
        return lire_champ(self.champs, CHAMPS_MPN)

    @property
    def farnell(self) -> str:
        return lire_champ(self.champs, CHAMPS_FARNELL)

    @property
    def criteres(self) -> Criteres:
        """Critères demandés : champs dédiés (Voltage, Tolerance, Technology, Power…), sinon
        ce qui est écrit dans la valeur d'un passif (« 100n/50V X7R », « 10k 1% 0.25W »).
        Une grandeur rangée dans le champ Technology (« 0.25W ») compte pour ce qu'elle est."""
        passif = self.type in TYPES_PASSIFS
        techno = lire_champ(self.champs, CHAMPS_TECHNOLOGIE)
        textes_libres = ([self.valeur] if passif else []) + ([techno] if techno else [])
        analyses = (parse_tension, parse_tolerance, parse_puissance)

        def chercher(champs, parse):
            for v in lire_champs(self.champs, champs):
                r = parse(v, nu=True)
                if r is not None:
                    return _arrondi(r)
            for t in textes_libres:
                r = parse(t, nu=False)
                if r is not None:
                    return _arrondi(r)
            return None

        if techno and any(p(techno, nu=False) is not None for p in analyses):
            techno = ""
        if not techno and passif:
            m = _RE_DIELECTRIQUE.search(self.valeur)
            techno = m.group(0) if m else ""
        return Criteres(
            tension=chercher(CHAMPS_TENSION, parse_tension),
            tolerance=chercher(CHAMPS_TOLERANCE, parse_tolerance),
            technologie=normaliser_technologie(techno),
            puissance=chercher(CHAMPS_PUISSANCE, parse_puissance),
        )

    def mpn_candidats(self) -> List[str]:
        """MPN à essayer, dans l'ordre : champs MPN, puis Value si ce n'est pas une grandeur
        (« STM32G431CBT6 », « TSX3225-25MHz », mais pas « 100n »)."""
        candidats = lire_champs(self.champs, CHAMPS_MPN)
        valeur_est_grandeur = self.type in TYPES_PASSIFS and parse_valeur(self.valeur) is not None
        if self.valeur and not valeur_est_grandeur and self.valeur not in candidats:
            candidats.append(self.valeur)
        return candidats


@dataclass
class Resultat:
    composant: Composant
    candidats: List[Entree] = field(default_factory=list)
    methode: str = ""  # "mpn", "farnell", "triplet", "valeur", "hors_servante", "non_monte" ou "" si non trouvé
    alertes: List[str] = field(default_factory=list)  # incohérences à signaler
    bac_hors_servante: str = BAC_HORS_SERVANTE

    @property
    def trouve(self) -> bool:
        return self.methode == "hors_servante" or bool(self.candidats)

    @property
    def entree(self) -> Optional[Entree]:
        return self.candidats[0] if self.candidats else None

    @property
    def bac(self) -> str:
        """Bac(s) du composant : « A17 », « A17, A18 » si plusieurs, « ? » si non trouvé,
        « DNP » si non monté, « CARTE » si hors servante (connecteurs…)."""
        if self.methode == "non_monte":
            return "DNP"
        if self.methode == "hors_servante":
            return self.bac_hors_servante
        if not self.candidats:
            return "?"
        bacs = list(dict.fromkeys(e.bac for e in self.candidats))
        return ", ".join(bacs)

    @property
    def farnell(self) -> str:
        return self.source_farnell[0]

    @property
    def source_farnell(self) -> Tuple[str, str]:
        """(code, source) : champ du symbole, sinon colonne farnell du CSV, sinon ("", "")."""
        code = self.composant.farnell
        if code:
            return code, "symbole"
        for e in self.candidats:
            if e.farnell:
                return e.farnell, "inventaire"
        return "", ""


# --------------------------------------------------------------------------------------
# Recherche
# --------------------------------------------------------------------------------------

Cle = Tuple[str, Tuple[str, object], str]


def cle_triplet(type_: str, valeur: str, boitier: str) -> Optional[Cle]:
    """Clé type + valeur + boîtier ; None s'il manque l'un des trois (une ligne « U,,SOT-23-5 »
    ne se trouve que par son MPN)."""
    t = normaliser_type(type_)
    b = normaliser_boitier(boitier)
    if not t or not b or not (valeur or "").strip():
        return None
    return (t, cle_valeur(valeur, t), b)


def incoherences(composant: Composant, entree: Entree) -> Tuple[List[str], List[str]]:
    """Compare un composant et une ligne d'inventaire trouvée par MPN.

    Renvoie (bloquantes, mineures) :
    - bloquantes : type ou valeur différents, le MPN du symbole est sans doute faux
      (copier-coller d'un autre composant) et le match par MPN est rejeté ;
    - mineures : boîtier différent, le match est gardé mais signalé.
    """
    bloquantes, mineures = [], []
    tc = _TYPES_EQUIVALENTS.get(composant.type, composant.type)
    te = normaliser_type(entree.type)
    te = _TYPES_EQUIVALENTS.get(te, te)
    if te and tc and te != tc:
        bloquantes.append(f"type {composant.type} ≠ {entree.type} (bac {entree.bac})")
    if composant.type in TYPES_PASSIFS and entree.valeur:
        vc, ve = parse_valeur(composant.valeur), parse_valeur(entree.valeur)
        if vc is not None and ve is not None and _arrondi(vc) != _arrondi(ve):
            bloquantes.append(
                f"valeur {composant.valeur} ≠ {entree.valeur} (bac {entree.bac})"
            )
    be = normaliser_boitier(entree.boitier)
    if be and composant.boitier and be != composant.boitier:
        mineures.append(f"boîtier {composant.boitier} ≠ {be} (bac {entree.bac})")
    mineures.extend(f"{e} (bac {entree.bac})" for e in composant.criteres.ecarts(entree.criteres))
    return bloquantes, mineures


class Index:
    """Index de l'inventaire, construit une fois puis interrogé pour chaque composant."""

    def __init__(self, entrees: Iterable[Entree], hors_servante: Iterable[str] = (),
                 bac_hors_servante: str = BAC_HORS_SERVANTE):
        """`hors_servante` : types (préfixes de référence, « J »…) jamais rangés dans la servante :
        bac CARTE d'office ; l'inventaire ne sert qu'à retrouver leur code Farnell."""
        self.entrees = list(entrees)
        self.bac_hors_servante = bac_hors_servante
        self.hors_servante = frozenset(normaliser_type(t) for t in hors_servante)
        self.par_mpn: Dict[str, List[Entree]] = defaultdict(list)
        self.par_farnell: Dict[str, List[Entree]] = defaultdict(list)
        self.par_triplet: Dict[Cle, List[Entree]] = defaultdict(list)
        self.par_valeur: Dict[tuple, List[Entree]] = defaultdict(list)  # non passifs sans boîtier
        for e in self.entrees:
            mpn = normaliser_mpn(e.mpn)
            if mpn:
                self.par_mpn[mpn].append(e)
            farnell = normaliser_mpn(e.farnell)
            if farnell:
                self.par_farnell[farnell].append(e)
            cle = cle_triplet(e.type, e.valeur, e.boitier)
            if cle:
                self.par_triplet[cle].append(e)
            t = normaliser_type(e.type)
            if t and t not in TYPES_PASSIFS and e.valeur and not normaliser_boitier(e.boitier):
                self.par_valeur[(t, cle_valeur(e.valeur, t))].append(e)

    def chercher(self, composant: Composant) -> Resultat:
        if composant.non_monte:
            return Resultat(composant, methode="non_monte")
        r = self._chercher(composant)
        if composant.type in self.hors_servante:
            return Resultat(composant, r.candidats, "hors_servante", r.alertes, self.bac_hors_servante)
        return r

    def _chercher(self, composant: Composant) -> Resultat:
        alertes: List[str] = []
        for mpn in composant.mpn_candidats():
            valides = self._par_code(composant, self.par_mpn, mpn, "MPN", alertes)
            if valides:
                return Resultat(composant, valides, "mpn", alertes)
        valides = self._par_code(composant, self.par_farnell, composant.farnell, "code Farnell", alertes)
        if valides:
            return Resultat(composant, valides, "farnell", alertes)
        cle = cle_triplet(composant.ref, composant.valeur, composant.empreinte)
        if cle:
            trouves = self.par_triplet.get(cle, [])
            demande = composant.criteres
            compatibles, ecartes = [], []
            for e in trouves:
                ecarts = demande.ecarts(e.criteres)
                if ecarts:
                    ecartes.append(f"bac {e.bac} écarté : " + ", ".join(ecarts))
                else:
                    compatibles.append(e)
            if compatibles:
                compatibles.sort(key=lambda e: demande.rang(e.criteres))  # tri stable
                return Resultat(composant, compatibles, "triplet", alertes)
            alertes.extend(ecartes)  # signalés seulement si aucun bac ne convient
        nommes = self.par_valeur.get((composant.type, cle_valeur(composant.valeur, composant.type)))
        if nommes:
            return Resultat(composant, list(nommes), "valeur", alertes)
        return Resultat(composant, alertes=alertes)

    @staticmethod
    def _par_code(composant, index, code: str, nom: str, alertes: List[str]) -> List[Entree]:
        """Lignes ayant ce MPN ou ce code Farnell, sans celles d'un autre type ou d'une autre valeur."""
        valides = []
        for e in index.get(normaliser_mpn(code), []):
            bloquantes, mineures = incoherences(composant, e)
            if bloquantes:
                alertes.append(f"{nom} {code} ignoré : " + ", ".join(bloquantes))
            else:
                alertes.extend(f"{nom} {code} : {m}" for m in mineures)
                valides.append(e)
        return valides

    def chercher_tous(self, composants: Iterable[Composant]) -> List[Resultat]:
        return [self.chercher(c) for c in composants]
