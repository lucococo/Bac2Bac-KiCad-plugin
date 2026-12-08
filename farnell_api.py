"""Client de l'API produits element14 / Farnell (Product Search API), avec cache local.

- Recherche par code commande Farnell (``id:``) ou par MPN (``manuPartNum:``, qui renvoie
  aussi les MPN qui *commencent* par le terme : on filtre les MPN exacts).
- Les réponses sont mises en cache dans un fichier JSON : un terme déjà cherché ne refait pas
  d'appel, et l'outil reste utilisable hors ligne.
- Sans clé API ou sans réseau, les fonctions lèvent FarnellErreur : l'appelant retombe sur la
  saisie manuelle. La clé n'apparaît jamais dans les messages ni dans le cache.

Usage en ligne de commande (pour tester) :
    python farnell_api.py 1828921
    python farnell_api.py RC0805FR-0710KL
"""

from __future__ import annotations

if __name__ == "__main__" and not __package__:
    # Lancé comme script (« python farnell_api.py ») : on se rattache au package pour les imports
    # relatifs (le dossier doit s'appeler servante_ibom, comme dans KiCad).
    import sys as _sys
    from pathlib import Path as _Path

    _ici = _Path(__file__).resolve().parent
    _sys.path.insert(0, str(_ici.parent))
    __package__ = _ici.name

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional, Union

from .matching import Criteres, formater_critere, normaliser_boitier, normaliser_mpn

URL_API = "https://api.element14.com/catalog/products"
INTERVALLE_MIN = 0.6  # s entre deux appels (limite de débit de l'API)

#: Un code commande Farnell : 6 à 8 chiffres, parfois suivis d'un suffixe (« 1828921RL »).
RE_CODE_FARNELL = re.compile(r"\d{6,8}[A-Z]{0,3}", re.IGNORECASE)


#: Statuts Farnell d'un code qui ne se commande plus (DIRECT_SHIP, lui, reste commandable).
STATUTS_PERIMES = frozenset({"NO_LONGER_MANUFACTURED", "NO_LONGER_STOCKED"})

#: Âge maximal (jours) d'une réponse en cache pour vérifier qu'un code existe toujours.
AGE_MAX_VERIFICATION = 7


class FarnellErreur(RuntimeError):
    """API indisponible (pas de clé, pas de réseau, clé refusée…)."""


def est_code_farnell(texte: str) -> bool:
    return bool(RE_CODE_FARNELL.fullmatch(texte.strip()))


def url_recherche(terme: str, magasin: str = "fr.farnell.com") -> str:
    """Page de recherche du site Farnell (pour le navigateur, sans clé API)."""
    return f"https://{magasin}/search?st={urllib.parse.quote(terme.strip())}"


# --------------------------------------------------------------------------------------
# Produit
# --------------------------------------------------------------------------------------

#: Attribut de valeur -> type de composant.
_ATTRIBUTS_VALEUR = {
    "résistance": "R",
    "resistance": "R",
    "capacité": "C",
    "capacitance": "C",
    "inductance": "L",
}

#: Mots de la catégorie (description Farnell) -> type, dans l'ordre de priorité.
_CATEGORIES = [
    ("ferrite", "FB"),
    ("résistance", "R"),
    ("resistor", "R"),
    ("condensateur", "C"),
    ("capacitor", "C"),
    ("inductance", "L"),
    ("inducteur", "L"),
    ("inductor", "L"),
    ("led", "D"),
    ("diode", "D"),
    ("mosfet", "Q"),
    ("transistor", "Q"),
    ("quartz", "Y"),
    ("cristal", "Y"),
    ("crystal", "Y"),
    ("résonateur", "Y"),
    ("connecteur", "J"),
    ("embase", "J"),
    ("connector", "J"),
]


@dataclass
class Produit:
    sku: str  # code commande Farnell
    mpn: str = ""
    fabricant: str = ""
    description: str = ""
    stock: int = 0
    statut: str = ""
    min_commande: int = 1
    bobine: bool = False  # True : re-reel (bobine reconditionnée, frais en plus)
    conditionnement: str = ""
    prix_unitaire: Optional[float] = None  # prix de la première tranche
    attributs: Dict[str, str] = field(default_factory=dict)  # libellé -> « valeur unité »

    @classmethod
    def depuis_api(cls, p: dict) -> "Produit":
        attributs = {}
        for a in p.get("attributes") or []:
            libelle = (a.get("attributeLabel") or "").replace("\xa0", " ").strip()
            valeur = (a.get("attributeValue") or "").strip()
            unite = (a.get("attributeUnit") or "").strip()
            if libelle and valeur and valeur != "-":
                attributs[libelle] = f"{valeur} {unite}".strip()
        prix = p.get("prices") or []
        return cls(
            sku=str(p.get("sku", "")),
            mpn=p.get("translatedManufacturerPartNumber") or "",
            fabricant=p.get("brandName") or p.get("vendorName") or "",
            description=p.get("displayName") or "",
            stock=int((p.get("stock") or {}).get("level") or p.get("inv") or 0),
            statut=p.get("productStatus") or "",
            min_commande=int(p.get("translatedMinimumOrderQuality") or 1),
            bobine=bool(p.get("reeling")),
            conditionnement=p.get("unitOfMeasure") or "",
            prix_unitaire=prix[0].get("cost") if prix else None,
            attributs=attributs,
        )

    @property
    def vivant(self) -> bool:
        """Le code se commande encore (ni plus fabriqué, ni plus stocké)."""
        return self.statut.upper() not in STATUTS_PERIMES

    @property
    def categorie(self) -> str:
        """« FABRICANT - MPN - Catégorie, détails » -> « Catégorie, détails »."""
        morceaux = self.description.split(" - ", 2)
        return morceaux[-1] if len(morceaux) == 3 else self.description

    @property
    def type(self) -> str:
        for libelle in self.attributs:
            t = _ATTRIBUTS_VALEUR.get(libelle.lower())
            if t:
                return t
        cat = self.categorie.split(",")[0].lower()
        for mot, t in _CATEGORIES:
            if re.search(rf"\b{re.escape(mot)}\b", cat):
                return t
        if any(re.search(r"\b(CI|IC)\b", l) for l in self.attributs):
            return "U"
        return ""

    @property
    def valeur(self) -> str:
        """« 10 kohm » -> « 10kohm » (formaté ensuite par inventaire.formater_valeur)."""
        for libelle, v in self.attributs.items():
            if libelle.lower() in _ATTRIBUTS_VALEUR:
                return v.replace(" ", "")
        return ""

    @property
    def boitier(self) -> str:
        """Premier attribut « boîtier » qui n'est pas une cote : « 0805 [2012 Metric] » -> 0805."""
        for libelle, v in self.attributs.items():
            l = libelle.lower()
            if not any(m in l for m in ("boîtier", "boitier", "package", "case")):
                continue
            if re.search(r"\d\s*mm\s*x", v.lower()):
                continue  # « 3.2mm x 2.5mm x 2mm »
            return self._avec_broches(normaliser_boitier(re.sub(r"\s*\[.*?\]", "", v)))
        return ""

    def _attribut(self, *libelles: str) -> str:
        index = {l.lower(): v for l, v in self.attributs.items()}
        for libelle in libelles:
            if index.get(libelle):
                return index[libelle]
        return ""

    @property
    def caracteristiques(self) -> Dict[str, str]:
        """Critères complémentaires d'un passif, au format de bacs.csv (« 100V », « 10% »,
        « X7R », « 0.25W ») ; vides si Farnell ne les donne pas."""
        t = self.type
        if t not in ("R", "C", "L"):
            return {}
        bruts = {
            "tension": self._attribut("tension (dc)", "tension nominale", "tension") if t == "C" else "",
            "tolerance": self._attribut(
                "tolérance de capacité", "tolérance de résistance", "tolérance d'inductance", "tolérance"
            ),
            "technologie": self._attribut("diélectrique", "technologie de résistance"),
            "puissance": self._attribut("puissance", "puissance nominale") if t == "R" else "",
        }
        return {nom: formater_critere(nom, v) for nom, v in bruts.items() if v}

    @property
    def criteres(self) -> Criteres:
        return Criteres.depuis_textes(**self.caracteristiques)

    def _avec_broches(self, boitier: str) -> str:
        """Farnell donne « SOT-23 » + « Nbre de broches : 5 » là où KiCad dit « SOT-23-5 »,
        et « SOIC » + 8 pour « SOIC-8 »."""
        m = re.match(r"\d+", self.attributs.get("Nbre de broches", ""))
        if not m:
            return boitier
        n = int(m.group(0))
        if boitier in ("SOT-23", "TSOT-23") and n != 3:
            return f"{boitier}-{n}"
        if re.fullmatch(r"(T?SSOP|SOIC|MSOP|VSSOP|TSSOP|[LT]QFP|V?QFN|W?DFN|SOP)", boitier):
            return f"{boitier}-{n}"
        return boitier

    def resume(self) -> str:
        prix = f", {self.prix_unitaire:.3f} €" if self.prix_unitaire is not None else ""
        bobine = " (re-reel)" if self.bobine else ""
        return (
            f"{self.sku}{bobine} : {self.fabricant} {self.mpn}, stock {self.stock}, "
            f"min {self.min_commande}{prix}"
        )

    def infos(self) -> Dict[str, str]:
        """Champs pré-remplis pour ajout.py."""
        return {
            "farnell": self.sku,
            "mpn": self.mpn,
            "fabricant": self.fabricant,
            "description": self.categorie,
            "type": self.type,
            "valeur": self.valeur,
            "boitier": self.boitier,
            **self.caracteristiques,
            "resume": self.resume(),
        }


def meilleur_code(produits: List[Produit]) -> Optional[Produit]:
    """Code à commander pour un prototype : en stock, suivi, bande découpée, petit minimum."""
    if not produits:
        return None
    return min(
        produits,
        key=lambda p: (
            p.stock <= 0,
            p.statut != "STOCKED",
            p.bobine,
            p.min_commande,
            p.prix_unitaire if p.prix_unitaire is not None else float("inf"),
        ),
    )


def mpn_exacts(produits: List[Produit], mpn: str) -> List[Produit]:
    cible = normaliser_mpn(mpn)
    return [p for p in produits if normaliser_mpn(p.mpn) == cible]


# --------------------------------------------------------------------------------------
# Client
# --------------------------------------------------------------------------------------


class ClientFarnell:
    def __init__(
        self,
        cle: str,
        magasin: str = "fr.farnell.com",
        cache: Optional[Union[str, Path]] = None,
        timeout: float = 10,
        ouvrir: Callable = urllib.request.urlopen,
        nb_resultats: int = 20,
    ):
        self.cle = (cle or "").strip()
        self.magasin = magasin
        self.chemin_cache = Path(cache) if cache else None
        self.timeout = timeout
        self.ouvrir = ouvrir
        self.nb_resultats = nb_resultats
        self._dernier_appel = 0.0
        self._cache: Dict[str, dict] = self._lire_cache()

    @property
    def disponible(self) -> bool:
        return bool(self.cle)

    # --- Recherches ----------------------------------------------------------------

    def par_code(
        self, code: str, forcer: bool = False, age_max_jours: Optional[int] = None
    ) -> Optional[Produit]:
        produits = self._chercher(f"id:{code.strip().upper()}", forcer, age_max_jours)
        return produits[0] if produits else None

    def verifier_code(self, code: str) -> Optional[Produit]:
        """Produit d'un code existant (symbole, bacs.csv), avec un cache de moins de
        AGE_MAX_VERIFICATION jours ; None si ce n'est pas un code Farnell ou s'il est inconnu."""
        if not est_code_farnell(code):
            return None
        return self.par_code(code, age_max_jours=AGE_MAX_VERIFICATION)

    def par_mpn(self, mpn: str, forcer: bool = False) -> List[Produit]:
        """Tous les produits dont le MPN commence par `mpn` (exacts en premier)."""
        produits = self._chercher(f"manuPartNum:{mpn.strip()}", forcer)
        exacts = mpn_exacts(produits, mpn)
        return exacts + [p for p in produits if p not in exacts]

    def code_pour_mpn(self, mpn: str) -> Optional[Produit]:
        """Meilleur code Farnell pour un MPN exact (None si aucun MPN identique)."""
        return meilleur_code(mpn_exacts(self.par_mpn(mpn), mpn))

    # --- Appel et cache ------------------------------------------------------------

    def _chercher(self, terme: str, forcer: bool, age_max_jours: Optional[int] = None) -> List[Produit]:
        cle_cache = f"{self.magasin}|{terme.upper()}"
        if age_max_jours is not None and cle_cache in self._cache:
            forcer = forcer or self._age_cache(cle_cache) > age_max_jours
        if not forcer and cle_cache in self._cache:
            return [Produit(**p) for p in self._cache[cle_cache]["produits"]]
        try:
            produits = self._appel(terme)
        except FarnellErreur:
            if cle_cache in self._cache:  # hors ligne : on se contente du cache
                return [Produit(**p) for p in self._cache[cle_cache]["produits"]]
            raise
        self._cache[cle_cache] = {"date": time.strftime("%Y-%m-%d"), "produits": [asdict(p) for p in produits]}
        self._ecrire_cache()
        return produits

    def _age_cache(self, cle_cache: str) -> float:
        """Âge en jours d'une réponse en cache (infini si date absente ou illisible)."""
        try:
            date = time.mktime(time.strptime(self._cache[cle_cache]["date"], "%Y-%m-%d"))
        except (KeyError, TypeError, ValueError, OverflowError):
            return float("inf")
        return (time.time() - date) / 86400

    def _appel(self, terme: str) -> List[Produit]:
        if not self.cle:
            raise FarnellErreur("pas de clé API Farnell (config.ini, section [farnell])")
        attente = INTERVALLE_MIN - (time.monotonic() - self._dernier_appel)
        if attente > 0:
            time.sleep(attente)
        params = {
            "term": terme,
            "storeInfo.id": self.magasin,
            "resultsSettings.offset": "0",
            "resultsSettings.numberOfResults": str(self.nb_resultats),
            "resultsSettings.responseGroup": "large",
            "callInfo.responseDataFormat": "json",
            "callInfo.apiKey": self.cle,
        }
        url = f"{URL_API}?{urllib.parse.urlencode(params)}"
        try:
            with self.ouvrir(url, timeout=self.timeout) as reponse:
                donnees = json.loads(reponse.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise FarnellErreur("clé API refusée par Farnell (HTTP %d)" % exc.code) from None
            raise FarnellErreur(f"erreur HTTP {exc.code} de l'API Farnell") from None
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise FarnellErreur(f"API Farnell injoignable ({self._masquer(exc)})") from None
        except ValueError:
            raise FarnellErreur("réponse illisible de l'API Farnell") from None
        finally:
            self._dernier_appel = time.monotonic()

        if "Fault" in donnees:
            raise FarnellErreur(f"API Farnell : {self._masquer(donnees['Fault'])}")
        produits = []
        for retour in donnees.values():
            if isinstance(retour, dict):
                produits.extend(Produit.depuis_api(p) for p in retour.get("products") or [])
        return produits

    def _masquer(self, objet) -> str:
        texte = str(objet)
        return texte.replace(self.cle, "***") if self.cle else texte

    def _lire_cache(self) -> Dict[str, dict]:
        if not self.chemin_cache or not self.chemin_cache.exists():
            return {}
        try:
            return json.loads(self.chemin_cache.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}  # cache corrompu : on repart de zéro

    def _ecrire_cache(self) -> None:
        if not self.chemin_cache:
            return
        self.chemin_cache.parent.mkdir(parents=True, exist_ok=True)
        temporaire = Path(str(self.chemin_cache) + ".tmp")
        temporaire.write_text(json.dumps(self._cache, ensure_ascii=False, indent=1), encoding="utf-8")
        temporaire.replace(self.chemin_cache)


# --------------------------------------------------------------------------------------
# Branchement dans ajout.py
# --------------------------------------------------------------------------------------


def recherche_pour_ajout(client: ClientFarnell):
    """Fonction de recherche pour ajout.Saisie.

    Renvoie un dict (produit trouvé), une liste de dicts (MPN proches, à choisir) ou None.
    Lève FarnellErreur si l'API est indisponible et que le cache ne connaît pas le terme.
    """

    def rechercher(saisie: str):
        if est_code_farnell(saisie):
            produit = client.par_code(saisie)
            return produit.infos() if produit else None
        produits = client.par_mpn(saisie)
        exacts = mpn_exacts(produits, saisie)
        if exacts:
            return meilleur_code(exacts).infos()
        # Pas de MPN identique : un candidat par MPN proche (le meilleur code de chacun).
        par_mpn: Dict[str, List[Produit]] = {}
        for p in produits:
            par_mpn.setdefault(normaliser_mpn(p.mpn), []).append(p)
        return [meilleur_code(ps).infos() for ps in par_mpn.values()][:8] or None

    return rechercher


def client_depuis_config(config) -> ClientFarnell:
    from .config import chemin_cache_farnell

    return ClientFarnell(config.cle_api_farnell, config.magasin_farnell, cache=chemin_cache_farnell())


def main(argv=None) -> int:
    import sys

    from .config import charger_config

    termes = (argv if argv is not None else sys.argv[1:]) or []
    if not termes:
        print(__doc__)
        return 1
    client = client_depuis_config(charger_config())
    for terme in termes:
        try:
            if est_code_farnell(terme):
                produits = [p for p in [client.par_code(terme)] if p]
            else:
                produits = client.par_mpn(terme)
        except FarnellErreur as exc:
            print(f"{terme} : {exc}")
            continue
        print(f"{terme} : {len(produits)} résultat(s)")
        for p in produits[:10]:
            print(f"  {p.resume()}")
            print(f"    type {p.type or '?'}, valeur {p.valeur or '-'}, boîtier {p.boitier or '-'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
