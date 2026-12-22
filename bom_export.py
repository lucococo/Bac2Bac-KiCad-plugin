"""Regroupement des résultats en lignes de BOM (et, à venir : BOM CSV Farnell, extra-data iBom).

Pur Python, testable hors KiCad.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List

from .inventaire import decouper_bac
from .matching import TYPES_PASSIFS, Criteres, Resultat, cle_valeur, parse_valeur

#: Mot ajouté à la recherche Farnell d'un passif sans MPN (« résistance 33R 0805 »).
_MOTS_RECHERCHE = {"R": "résistance", "C": "condensateur", "L": "inductance", "FB": "ferrite"}


def cle_tri_ref(ref: str):
    """Tri naturel : C2 avant C10."""
    return [int(m) if m.isdigit() else m for m in re.split(r"(\d+)", ref)]


@dataclass
class LigneBom:
    """Composants identiques (même bac, même valeur, même boîtier, même MPN/Farnell)."""

    refs: List[str]
    type: str
    valeur: str
    boitier: str
    empreinte: str
    mpn: str
    bac: str
    farnell: str
    source_farnell: str  # "symbole", "inventaire" ou ""
    methode: str  # "mpn", "farnell", "triplet", "valeur", "hors_servante", "non_monte" ou ""
    alertes: Dict[str, List[str]] = field(default_factory=dict)  # message -> références
    criteres: Criteres = field(default_factory=Criteres)  # tension, tolérance… demandées

    @property
    def quantite(self) -> int:
        return len(self.refs)

    @property
    def trouve(self) -> bool:
        return self.methode in ("mpn", "farnell", "triplet", "valeur", "hors_servante")

    @property
    def non_monte(self) -> bool:
        return self.methode == "non_monte"

    @property
    def refs_texte(self) -> str:
        return ", ".join(self.refs)

    def alertes_texte(self) -> List[str]:
        return [f"{', '.join(refs)} : {message}" for message, refs in self.alertes.items()]

    @property
    def mpn_ou_valeur(self) -> str:
        """MPN à copier : le MPN, sinon la valeur si c'en est un (« W5500 », pas « 10k »)."""
        if self.mpn:
            return self.mpn
        if self.type in TYPES_PASSIFS and parse_valeur(self.valeur) is not None:
            return ""
        return self.valeur

    @property
    def terme_recherche(self) -> str:
        """Ce qu'on cherche sur Farnell : code commande, sinon MPN, sinon « résistance 33R 0805 »."""
        if self.farnell:
            return self.farnell
        if self.mpn_ou_valeur:
            return self.mpn_ou_valeur
        mots = [_MOTS_RECHERCHE.get(self.type, ""), self.valeur, self.boitier]
        return " ".join(m for m in mots if m)

    def texte_ligne(self) -> str:
        """Ligne complète, séparée par des tabulations (se colle dans un tableur)."""
        return "\t".join(
            [self.bac, str(self.quantite), self.refs_texte, self.valeur, self.boitier,
             self.criteres.texte(), self.mpn, self.farnell]
        )


def _ordre(l: LigneBom):
    """Trouvés par bac (servante dans l'ordre des tiroirs, puis CARTE…), non trouvés, DNP."""
    if l.non_monte:
        return (3, [], cle_tri_ref(l.refs[0]))
    if not l.trouve:
        return (2, [], cle_tri_ref(l.refs[0]))
    premier_bac = l.bac.split(",")[0].strip()
    d = decouper_bac(premier_bac)
    if d:
        return (0, [d[0], d[1]], cle_tri_ref(l.refs[0]))
    return (1, [premier_bac], cle_tri_ref(l.refs[0]))


def grouper(resultats: List[Resultat]) -> List[LigneBom]:
    groupes: Dict[tuple, LigneBom] = {}
    for r in resultats:
        c = r.composant
        mpn = c.mpn or (r.entree.mpn if r.entree else "")
        farnell, source = r.source_farnell
        # Non-passif avec MPN : la valeur n'est souvent qu'une étiquette (test points « TP5V »,
        # « TPAD1 »…) ; on regroupe par MPN. Passifs : par valeur (un MPN incohérent est signalé).
        if mpn and c.type not in TYPES_PASSIFS:
            cle_val = ("mpn",)
        else:
            cle_val = cle_valeur(c.valeur, c.type)
        criteres = c.criteres
        cle = (r.bac, r.methode, c.type, cle_val, c.boitier, mpn.upper(), farnell, criteres)
        ligne = groupes.get(cle)
        if ligne is None:
            ligne = groupes[cle] = LigneBom(
                refs=[], type=c.type, valeur=c.valeur, boitier=c.boitier, empreinte=c.empreinte,
                mpn=mpn, bac=r.bac, farnell=farnell, source_farnell=source, methode=r.methode,
                criteres=criteres,
            )
        elif cle_val == ("mpn",) and c.valeur not in ligne.valeur.split(", "):
            ligne.valeur = f"{ligne.valeur}, {c.valeur}"
        ligne.refs.append(c.ref)
        for a in r.alertes:
            ligne.alertes.setdefault(a, []).append(c.ref)

    for l in groupes.values():
        l.refs.sort(key=cle_tri_ref)
        for refs in l.alertes.values():
            refs.sort(key=cle_tri_ref)
    return sorted(groupes.values(), key=_ordre)


# --------------------------------------------------------------------------------------
# Codes Farnell manquants (API)
# --------------------------------------------------------------------------------------


def lignes_a_referencer(lignes: List[LigneBom]) -> List[LigneBom]:
    """Lignes à monter sans code Farnell (section « à commander / à référencer »)."""
    return [l for l in lignes if not l.non_monte and not l.farnell]


def incoherences_produit(l: LigneBom, produit) -> List[str]:
    """Différences entre une ligne de BOM et le produit Farnell trouvé pour son MPN.

    Le MPN d'un symbole est parfois faux (copier-coller) : on ne commande que si le type, la
    valeur (passifs) et la taille impériale (0603, 0805…) correspondent à l'empreinte, et si
    sa tension, sa tolérance, sa technologie et sa puissance conviennent (champs du symbole).
    `produit` a les attributs sku, type, valeur, boitier (farnell_api.Produit).
    """
    from .matching import _TYPES_EQUIVALENTS, normaliser_boitier

    pb = []
    tl = _TYPES_EQUIVALENTS.get(l.type, l.type)
    tp = _TYPES_EQUIVALENTS.get(produit.type, produit.type)
    if tl and tp and tl != tp:
        pb.append(f"type {produit.type} ≠ {l.type}")
    if l.type in TYPES_PASSIFS:
        vl, vp = parse_valeur(l.valeur), parse_valeur(produit.valeur)
        if vl is not None and vp is not None and f"{vl:.6g}" != f"{vp:.6g}":
            pb.append(f"valeur {produit.valeur} ≠ {l.valeur}")
    bp = normaliser_boitier(produit.boitier)
    if re.fullmatch(r"\d{4}", l.boitier or "") and re.fullmatch(r"\d{4}", bp) and bp != l.boitier:
        pb.append(f"boîtier {bp} ≠ {l.boitier}")
    criteres_produit = getattr(produit, "criteres", None)
    if criteres_produit is not None:
        pb.extend(l.criteres.ecarts(criteres_produit))
    return pb


def verifier_farnell(lignes: List[LigneBom], verifier) -> List[str]:
    """Vérifie que les codes Farnell déjà connus (champ Farnell/Supplier_Ref du symbole,
    colonne farnell de bacs.csv) se commandent toujours.

    `verifier(code)` renvoie le produit Farnell (attribut `vivant`) ou None si le code est
    inconnu chez Farnell (ou n'en est pas un : code RS, Mouser…), et lève une exception si
    l'API est indisponible : les codes non vérifiés sont alors gardés tels quels.
    Un code valide est gardé (pas de recherche par MPN) ; un code périmé est retiré de la
    ligne (alerte), pour que completer_farnell cherche un remplaçant à partir du MPN.
    Renvoie les messages à afficher.
    """
    messages = []
    deja: Dict[str, object] = {}
    verifies = perimes = 0
    for l in lignes:
        if l.non_monte or not l.farnell or l.source_farnell not in ("symbole", "inventaire"):
            continue
        code = l.farnell.strip().upper()
        if code not in deja:
            try:
                deja[code] = verifier(code)
            except Exception as exc:  # API indisponible : codes gardés sans vérification
                messages.append(f"Vérification des codes Farnell interrompue : {exc}")
                break
        produit = deja[code]
        verifies += 1
        if produit is not None and getattr(produit, "vivant", True):
            continue
        raison = f"plus commandable ({produit.statut})" if produit is not None else "introuvable chez Farnell"
        source = "symbole" if l.source_farnell == "symbole" else "bacs.csv"
        l.alertes[f"code Farnell {l.farnell} ({source}) périmé : {raison}"] = list(l.refs)
        l.farnell, l.source_farnell = "", ""
        perimes += 1
    if verifies:
        messages.insert(0, f"{verifies} code(s) Farnell existant(s) vérifié(s), {perimes} périmé(s).")
    return messages


def completer_farnell(lignes: List[LigneBom], chercher) -> List[str]:
    """Cherche le code Farnell des lignes qui n'en ont pas, à partir de leur MPN exact.

    `chercher(mpn)` renvoie le produit Farnell (sku, type, valeur, boitier) ou None, et lève
    une exception si l'API est indisponible : on s'arrête alors, en gardant ce qui a été trouvé.
    Un produit incohérent avec l'empreinte n'est pas retenu (alerte sur la ligne).
    Renvoie les messages à afficher.
    """
    messages = []
    deja: Dict[str, object] = {}
    for l in lignes_a_referencer(lignes):
        mpn = l.mpn_ou_valeur
        if not mpn:
            continue
        if mpn.upper() not in deja:
            try:
                deja[mpn.upper()] = chercher(mpn)
            except Exception as exc:  # API indisponible : on garde ce qu'on a
                messages.append(f"Recherche Farnell interrompue : {exc}")
                break
        produit = deja[mpn.upper()]
        if not produit:
            continue
        if not getattr(produit, "vivant", True):
            l.alertes[f"code Farnell {produit.sku} non retenu pour {mpn} : {produit.statut}"] = list(l.refs)
            continue
        pb = incoherences_produit(l, produit)
        if pb:
            alerte = f"code Farnell {produit.sku} non retenu pour {mpn} : " + ", ".join(pb)
            l.alertes[alerte] = list(l.refs)
            continue
        l.farnell, l.source_farnell = produit.sku, "api"
    trouves = sum(1 for l in lignes if l.source_farnell == "api")
    rejetes = sum(1 for l in lignes for a in l.alertes if a.startswith("code Farnell") and " non retenu " in a)
    if trouves:
        messages.insert(0, f"{trouves} code(s) Farnell trouvé(s) par l'API.")
    if rejetes:
        messages.append(f"{rejetes} code(s) Farnell non retenu(s) : MPN incohérent ou périmé (voir Alertes).")
    return messages


# --------------------------------------------------------------------------------------
# BOM CSV pour Farnell
# --------------------------------------------------------------------------------------

ENTETE_BOM_FARNELL = [
    "Code Farnell", "Quantité", "Qté par carte", "Références", "Valeur", "Boîtier", "Critères",
    "Empreinte", "MPN", "Bac",
]


def ecrire_bom_farnell(chemin, lignes: List[LigneBom], nombre_cartes: int = 1) -> int:
    """BOM à importer chez Farnell (outil d'import de BOM : colonnes code + quantité).

    Lignes non montées exclues ; lignes sans code Farnell gardées (code vide) pour qu'aucun
    composant ne soit oublié. UTF-8 avec BOM pour qu'Excel lise les accents.
    Renvoie le nombre de lignes écrites.
    """
    import csv
    from pathlib import Path

    montees = [l for l in lignes if not l.non_monte]
    # Lignes avec code d'abord (prêtes à commander), puis celles à référencer.
    montees.sort(key=lambda l: not l.farnell)
    with open(Path(chemin), "w", encoding="utf-8-sig", newline="") as f:
        ecrivain = csv.writer(f)
        ecrivain.writerow(ENTETE_BOM_FARNELL)
        for l in montees:
            ecrivain.writerow([
                l.farnell, l.quantite * nombre_cartes, l.quantite, l.refs_texte, l.valeur,
                l.boitier, l.criteres.texte(), l.empreinte, l.mpn_ou_valeur, l.bac,
            ])
    return len(montees)


# --------------------------------------------------------------------------------------
# Données supplémentaires pour iBom (--extra-data-file)
# --------------------------------------------------------------------------------------

#: Champs ajoutés par le plugin dans l'iBom.
CHAMPS_IBOM = ["Bac", "Farnell", "MPN"]
CHAMP_DNP_IBOM = "kicad_dnp"


def ecrire_extra_data(chemin, lignes: List[LigneBom], champs_par_ref: Dict[str, Dict[str, str]]) -> None:
    """Fichier XML au format de l'export BOM de KiCad, lu par iBom (--extra-data-file).

    iBom prend alors *tous* ses champs supplémentaires dans ce fichier : on y recopie donc les
    champs des empreintes, puis on ajoute Bac, Farnell, MPN et le marqueur DNP.
    """
    from xml.etree import ElementTree as ET

    racine = ET.Element("export", version="E")
    composants = ET.SubElement(racine, "components")
    for l in lignes:
        for ref in l.refs:
            champs = dict(champs_par_ref.get(ref, {}))
            for nom in ("Reference", "Value", "Footprint"):
                champs.pop(nom, None)
            champs.update({"Bac": l.bac, "Farnell": l.farnell, "MPN": l.mpn_ou_valeur})
            if l.non_monte:
                champs[CHAMP_DNP_IBOM] = "DNP"
            comp = ET.SubElement(composants, "comp", ref=ref)
            ET.SubElement(comp, "value").text = l.valeur
            ET.SubElement(comp, "footprint").text = l.empreinte
            noeud_champs = ET.SubElement(comp, "fields")
            for nom, valeur in champs.items():
                ET.SubElement(noeud_champs, "field", name=nom).text = valeur
    ET.ElementTree(racine).write(str(chemin), encoding="utf-8", xml_declaration=True)
