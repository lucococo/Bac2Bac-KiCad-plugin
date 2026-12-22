"""Lecture et écriture de bacs.csv, garde-fous de saisie, calcul des bacs libres.

Le séparateur (« , » ou « ; » pour Excel en français), l'encodage et les fins de ligne sont
détectés à la lecture. L'écriture se fait **uniquement par ajout en fin de fichier** : les
lignes existantes, les colonnes ajoutées à la main et les commentaires restent intacts.
"""

from __future__ import annotations

import codecs
import csv
import io
import os
import re
import shutil
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import List, Optional, Union

from .cabinet import Cabinet, load_cabinet
from .matching import (
    BAC_HORS_SERVANTE,
    CRITERES,
    Entree,
    Index,
    cle_triplet,
    formater_critere,
    normaliser_boitier,
    normaliser_mpn,
    normaliser_type,
    parse_valeur,
)

COLONNES = ("bac", "type", "valeur", "boitier", "mpn", "farnell")

#: Colonnes facultatives : critères complémentaires du matching (vides = non précisés).
#: Un bacs.csv sans ces colonnes reste valide ; un nouveau fichier les a toutes.
COLONNES_CRITERES = CRITERES

#: Bac spécial : la pièce est dans le bac de fabrication propre à chaque carte.
BAC_CARTE = BAC_HORS_SERVANTE

#: Nombre de bacs par tiroir (surchargé par config.ini).
BACS_PAR_TIROIR = 42

_RE_BAC_SERVANTE = re.compile(r"([A-Z]+)(\d+)")  # comme l'application : « AA3 » est un bac


class InventaireModifie(RuntimeError):
    """bacs.csv a été modifié (dans un tableur ?) depuis son chargement."""


# --------------------------------------------------------------------------------------
# Bacs et valeurs
# --------------------------------------------------------------------------------------


def est_bac_servante(bac: str) -> bool:
    """« A17 » -> True ; « CARTE », « ARMOIRE », « ETAGERE 2 »… -> False (emplacements hors
    servante, ignorés dans le calcul des bacs libres)."""
    return bool(_RE_BAC_SERVANTE.fullmatch(bac.strip().upper()))


def decouper_bac(bac: str) -> Optional[tuple]:
    """« A17 » -> (« A », 17) ; bac hors servante -> None."""
    m = _RE_BAC_SERVANTE.fullmatch(bac.strip().upper())
    return (m.group(1), int(m.group(2))) if m else None


_PREFIXES_R = [(1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, "")]
_PREFIXES_CL = [(1.0, ""), (1e-3, "m"), (1e-6, "u"), (1e-9, "n"), (1e-12, "p")]


def formater_valeur(texte: str, type_: str) -> str:
    """Écriture canonique d'une valeur, pour que bacs.csv reste homogène.

    R : « 4.7k » -> « 4k7 », « 49.9 » -> « 49R9 », « 100 » -> « 100R », « 1MEG » -> « 1M ».
    C, L : « 0.1uF » -> « 100n », « 4.7µF » -> « 4u7 », « 10uH » -> « 10u ».
    Autres types, ou valeur illisible : texte inchangé (sans espaces aux extrémités).
    """
    texte = (texte or "").strip()
    t = normaliser_type(type_)
    v = parse_valeur(texte)
    if t not in ("R", "C", "L") or v is None:
        return texte
    if v == 0:
        return "0R" if t == "R" else "0"
    prefixes = _PREFIXES_R if t == "R" else _PREFIXES_CL
    facteur, lettre = prefixes[-1]
    for f, p in prefixes:
        if v >= f * (1 - 1e-9):
            facteur, lettre = f, p
            break
    mantisse = f"{v / facteur:.4g}"
    if t == "R" and not lettre:
        lettre = "R"
    if "." in mantisse:
        ent, dec = mantisse.split(".")
        resultat = f"{ent}{lettre or '.'}{dec}"
    else:
        resultat = mantisse + lettre
    # Sécurité : valeur hors des plages habituelles (« 1e-07R »…) -> texte saisi inchangé.
    relu = parse_valeur(resultat)
    if relu is None or abs(relu - v) > abs(v) * 1e-9:
        return texte
    return resultat


# --------------------------------------------------------------------------------------
# Inventaire
# --------------------------------------------------------------------------------------


@dataclass
class Inventaire:
    chemin: Path
    delimiteur: str = ","
    encodage: str = "utf-8"
    entrees: List[Entree] = field(default_factory=list)
    entete: List[str] = field(default_factory=lambda: list(COLONNES + COLONNES_CRITERES))
    fin_ligne: str = "\n"
    bacs_par_tiroir: int = BACS_PAR_TIROIR
    cabinet: Optional[Cabinet] = None  # réglages partagés avec l'application, s'il y en a
    _octets: Optional[bytes] = field(default=None, repr=False)  # contenu lu, None si absent
    _a_ecrire: List[Entree] = field(default_factory=list, repr=False)

    def index(self, hors_servante=()) -> Index:
        return Index(self.entrees, self.types_hors_servante(hors_servante), self.bac_hors_servante)

    # --- Réglages de la servante : ceux de l'application (bacs.cabinet.json), sinon config.ini ---

    def types_hors_servante(self, defaut=()) -> tuple:
        return self.cabinet.outside_types if self.cabinet else tuple(defaut)

    @property
    def bac_hors_servante(self) -> str:
        return self.cabinet.outside_label if self.cabinet else BAC_CARTE

    def capacite(self, tiroir: str) -> int:
        """Nombre de bacs du tiroir."""
        capacites = self.cabinet.capacities if self.cabinet else {}
        return capacites.get(tiroir, self.bacs_par_tiroir)

    def colonnes_criteres(self) -> List[str]:
        """Critères complémentaires présents dans l'en-tête (les seuls qu'on peut écrire)."""
        return [c for c in COLONNES_CRITERES if c in self.entete]

    # --- Garde-fous ----------------------------------------------------------------

    def doublon(self, mpn: str = "", farnell: str = "") -> Optional[Entree]:
        """Ligne existante ayant le même MPN ou le même code Farnell."""
        mpn_n = normaliser_mpn(mpn)
        far_n = normaliser_mpn(farnell)
        for e in self.entrees:
            if mpn_n and normaliser_mpn(e.mpn) == mpn_n:
                return e
            if far_n and normaliser_mpn(e.farnell) == far_n:
                return e
        return None

    def meme_triplet(self, type_: str, valeur: str, boitier: str) -> List[Entree]:
        """Lignes existantes de même type, même valeur et même boîtier."""
        cle = cle_triplet(type_, valeur, boitier)
        if not cle:
            return []
        return [e for e in self.entrees if cle_triplet(e.type, e.valeur, e.boitier) == cle]

    def occupants(self, bac: str) -> List[Entree]:
        bac = bac.strip().upper()
        return [e for e in self.entrees if e.bac == bac]

    # --- Bacs libres ---------------------------------------------------------------

    def tiroir_du_type(self, type_: str) -> Optional[str]:
        """Tiroir le plus utilisé par ce type de composant, ou None."""
        t = normaliser_type(type_)
        compte = Counter(
            decouper_bac(e.bac)[0]
            for e in self.entrees
            if decouper_bac(e.bac) and normaliser_type(e.type) == t
        )
        return compte.most_common(1)[0][0] if compte else None

    def tiroirs_utilises(self) -> List[str]:
        return sorted({decouper_bac(e.bac)[0] for e in self.entrees if decouper_bac(e.bac)})

    def bacs_libres(self, tiroir: str) -> List[str]:
        occupes = {
            decouper_bac(e.bac)[1]
            for e in self.entrees
            if decouper_bac(e.bac) and decouper_bac(e.bac)[0] == tiroir
        }
        return [f"{tiroir}{n}" for n in range(1, self.capacite(tiroir) + 1) if n not in occupes]

    def proposer_bac(self, type_: str, valeur: str = "") -> Optional[str]:
        """Bac libre proposé pour un nouveau composant.

        Dans le tiroir de son type, le bac libre le plus proche de la place qu'il aurait dans
        l'ordre des valeurs (juste après la valeur inférieure la plus proche). Sans tiroir pour
        ce type : premier bac du premier tiroir vide. None si la servante est pleine.
        """
        tiroir = self.tiroir_du_type(type_)
        if tiroir is None or not self.bacs_libres(tiroir):
            utilises = self.tiroirs_utilises()
            existants = list(self.cabinet.capacities) if self.cabinet else []
            for lettre in existants or "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
                if lettre not in utilises:
                    return f"{lettre}1"
            for lettre in existants or utilises:
                libres = self.bacs_libres(lettre)
                if libres:
                    return libres[0]
            return None

        libres = [decouper_bac(b)[1] for b in self.bacs_libres(tiroir)]
        cible = self._position_cible(tiroir, type_, valeur)
        meilleur = min(libres, key=lambda n: (abs(n - cible), n < cible))
        return f"{tiroir}{meilleur}"

    def _position_cible(self, tiroir: str, type_: str, valeur: str) -> int:
        t = normaliser_type(type_)
        v = parse_valeur(valeur)
        if v is None:
            return 1
        voisins = []
        for e in self.entrees:
            d = decouper_bac(e.bac)
            ve = parse_valeur(e.valeur)
            if d and d[0] == tiroir and normaliser_type(e.type) == t and ve is not None:
                voisins.append((ve, d[1]))
        inferieurs = [(ve, n) for ve, n in voisins if ve < v]
        if inferieurs:
            return max(inferieurs)[1] + 1  # juste après la valeur inférieure la plus proche
        superieurs = [(ve, n) for ve, n in voisins if ve > v]
        return max(min(superieurs)[1] - 1, 1) if superieurs else 1

    # --- Écriture ------------------------------------------------------------------

    def nouvelle_entree(
        self,
        bac: str,
        type_: str,
        valeur: str = "",
        boitier: str = "",
        mpn: str = "",
        farnell: str = "",
        **criteres: str,
    ) -> Entree:
        """Construit une ligne normalisée (type, valeur, boîtier, bac, critères complémentaires
        tension/tolerance/technologie/puissance en forme canonique)."""
        inconnus = set(criteres) - set(COLONNES_CRITERES)
        if inconnus:
            raise TypeError(f"critère(s) inconnu(s) : {', '.join(sorted(inconnus))}")
        return Entree(
            bac=bac.strip().upper(),
            type=normaliser_type(type_),
            valeur=formater_valeur(valeur, type_),
            boitier=normaliser_boitier(boitier),
            mpn=mpn.strip(),
            farnell=farnell.strip(),
            **{nom: formater_critere(nom, v) for nom, v in criteres.items()},
        )

    def ajouter(self, entree: Entree) -> Entree:
        """Ajoute une ligne (en mémoire ; écrite par sauvegarder())."""
        entree = replace(entree, ligne=self._prochaine_ligne())
        self.entrees.append(entree)
        self._a_ecrire.append(entree)
        return entree

    def _prochaine_ligne(self) -> int:
        return max([e.ligne for e in self.entrees] + [1]) + 1

    def sauvegarder(self) -> Optional[Path]:
        """Ajoute les nouvelles lignes en fin de fichier, après sauvegarde dans bacs.csv.bak.

        Renvoie le chemin de la sauvegarde (None si le fichier n'existait pas).
        Lève InventaireModifie si le fichier a changé depuis le chargement, et PermissionError
        s'il est verrouillé (ouvert dans Excel).
        """
        if not self._a_ecrire:
            return None
        actuel = self.chemin.read_bytes() if self.chemin.exists() else None
        if actuel != self._octets:
            raise InventaireModifie(
                f"{self.chemin.name} a été modifié depuis son chargement : rechargez-le."
            )
        manquantes = [c for c in COLONNES if c not in self.entete]
        manquantes += [
            c for c in COLONNES_CRITERES
            if c not in self.entete and any(getattr(e, c) for e in self._a_ecrire)
        ]
        if manquantes:
            raise ValueError(
                f"{self.chemin.name} : colonne(s) {', '.join(manquantes)} absente(s) de l'en-tête "
                "(ajoutez-la(les) à la première ligne, dans le tableur)."
            )

        tampon = io.StringIO()
        ecrivain = csv.writer(tampon, delimiter=self.delimiteur, lineterminator=self.fin_ligne)
        if actuel is None:
            ecrivain.writerow(self.entete)
        for e in self._a_ecrire:
            valeurs = {c: getattr(e, c) for c in COLONNES + COLONNES_CRITERES}
            ecrivain.writerow([valeurs.get(c, "") for c in self.entete])
        ajout = tampon.getvalue()

        if actuel is not None:
            texte_actuel = actuel.decode(self.encodage)
            if texte_actuel and not texte_actuel.endswith(("\n", "\r")):
                ajout = self.fin_ligne + ajout
        try:
            octets_ajout = ajout.encode(self._encodage_ajout(actuel))
        except UnicodeEncodeError as exc:
            raise ValueError(f"caractère non représentable en {self.encodage} : {exc}") from exc
        nouveau = (actuel or b"") + octets_ajout

        sauvegarde = None
        if actuel is not None:
            sauvegarde = Path(str(self.chemin) + ".bak")
            shutil.copy2(self.chemin, sauvegarde)
        temporaire = Path(str(self.chemin) + ".tmp")
        temporaire.write_bytes(nouveau)
        try:
            os.replace(temporaire, self.chemin)
        except OSError:
            temporaire.unlink(missing_ok=True)
            raise
        self._octets = nouveau
        self._a_ecrire.clear()
        return sauvegarde

    def _encodage_ajout(self, actuel: Optional[bytes]) -> str:
        # On n'ajoute jamais de BOM au milieu du fichier.
        if self.encodage == "utf-8-sig" and actuel is not None:
            return "utf-8"
        return self.encodage


# --------------------------------------------------------------------------------------
# Lecture
# --------------------------------------------------------------------------------------


def _normaliser_entete(nom: str) -> str:
    """« Boîtier » -> « boitier », « MPN » -> « mpn »."""
    nom = unicodedata.normalize("NFKD", nom.strip().lower())
    return "".join(c for c in nom if not unicodedata.combining(c))


def detecter_delimiteur(premiere_ligne: str) -> str:
    candidats = [";", ",", "\t"]
    return max(candidats, key=premiere_ligne.count) if premiere_ligne else ","


def _decoder(donnees: bytes) -> tuple:
    if donnees.startswith(codecs.BOM_UTF8):
        return donnees[len(codecs.BOM_UTF8):].decode("utf-8"), "utf-8-sig"
    # Excel enregistre souvent en cp1252 (« CSV séparateur point-virgule ») plutôt qu'en UTF-8.
    for encodage in ("utf-8", "cp1252"):
        try:
            return donnees.decode(encodage), encodage
        except UnicodeDecodeError:
            continue
    return donnees.decode("latin-1"), "latin-1"


def charger(chemin: Union[str, Path], bacs_par_tiroir: int = BACS_PAR_TIROIR) -> Inventaire:
    """Charge bacs.csv. Un fichier absent donne un inventaire vide (créé à la sauvegarde)."""
    chemin = Path(chemin)
    cabinet = load_cabinet(chemin)
    if not chemin.exists():
        return Inventaire(chemin, bacs_par_tiroir=bacs_par_tiroir, cabinet=cabinet)

    octets = chemin.read_bytes()
    texte, encodage = _decoder(octets)
    premiere = texte.splitlines()[0] if texte else ""
    delim = detecter_delimiteur(premiere)
    fin_ligne = "\r\n" if "\r\n" in texte else "\n"
    inv = Inventaire(
        chemin,
        delim,
        encodage,
        fin_ligne=fin_ligne,
        bacs_par_tiroir=bacs_par_tiroir,
        cabinet=cabinet,
        _octets=octets,
    )

    lecteur = csv.reader(io.StringIO(texte), delimiter=delim)
    try:
        inv.entete = [_normaliser_entete(c) for c in next(lecteur)]
    except StopIteration:
        inv.entete = list(COLONNES + COLONNES_CRITERES)
        return inv
    if "bac" not in inv.entete:
        raise ValueError(f"{chemin} : colonne « bac » absente (en-tête lu : {inv.entete})")

    for num, ligne in enumerate(lecteur, start=2):
        valeurs = dict(zip(inv.entete, (c.strip() for c in ligne)))
        if not any(valeurs.values()):
            continue  # ligne vide
        bac = valeurs.get("bac", "")
        if not bac or bac.startswith("#"):
            continue  # ligne sans bac ou commentaire
        inv.entrees.append(
            Entree(
                bac=bac.upper(),
                type=valeurs.get("type", ""),
                valeur=valeurs.get("valeur", ""),
                boitier=valeurs.get("boitier", ""),
                mpn=valeurs.get("mpn", ""),
                farnell=valeurs.get("farnell", ""),
                ligne=num,
                **{c: valeurs.get(c, "") for c in COLONNES_CRITERES},
            )
        )
    return inv
