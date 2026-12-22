"""Saisie de nouvelles entrées dans bacs.csv, par exemple à la réception d'une commande.

Usage :
    python ajout.py                 # bacs.csv indiqué dans config.ini
    python ajout.py --csv autre.csv

Pour chaque composant : on tape le code Farnell ou le MPN, puis le type, la valeur, le
boîtier et, pour les passifs, les critères complémentaires (tension, tolérance, technologie,
puissance, si bacs.csv a ces colonnes) ; le script propose un bac libre (Entrée pour valider) et ajoute la ligne.
Garde-fous : un MPN ou un code Farnell déjà présent renvoie le bac existant, un bac occupé
ou un composant identique déjà rangé demande confirmation, bacs.csv.bak est créé avant
chaque écriture.
"""

from __future__ import annotations

if __name__ == "__main__" and not __package__:
    # Lancé comme script (« python ajout.py ») : on se rattache au package pour les imports
    # relatifs (le dossier doit s'appeler bac2bac_kicad, comme dans KiCad).
    import sys as _sys
    from pathlib import Path as _Path

    _ici = _Path(__file__).resolve().parent
    _sys.path.insert(0, str(_ici.parent))
    __package__ = _ici.name

import argparse
import sys
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional

from .inventaire import (
    Inventaire,
    InventaireModifie,
    charger,
    decouper_bac,
    est_bac_servante,
    formater_valeur,
)
from .farnell_api import FarnellErreur, client_depuis_config, est_code_farnell, recherche_pour_ajout
from .journal import log_additions
from .matching import (
    Entree,
    TYPES_PASSIFS,
    formater_critere,
    normaliser_boitier,
    normaliser_type,
    parse_puissance,
    parse_tension,
    parse_tolerance,
    parse_valeur,
)

#: Critères complémentaires demandés selon le type (les autres types n'en ont pas).
CRITERES_PAR_TYPE = {
    "R": ("tolerance", "puissance", "technologie"),
    "C": ("tension", "tolerance", "technologie"),
    "CP": ("tension", "tolerance", "technologie"),
    "L": ("tolerance",),
}

_QUESTIONS_CRITERES = {
    "tension": ("Voltage (e.g. 50V)", parse_tension),
    "tolerance": ("Tolerance (e.g. 1%)", parse_tolerance),
    "technologie": ("Technology (e.g. X7R, C0G, thin film)", None),
    "puissance": ("Power (e.g. 0.25W, 1/4W)", parse_puissance),
}

#: Recherche d'informations sur un composant (branchée sur farnell_api à l'étape 3).
#: Renvoie un dict pouvant contenir mpn, farnell, fabricant, description, type, valeur, boitier.
Recherche = Callable[[str], Optional[Dict[str, str]]]


def decrire(e: Entree) -> str:
    morceaux = [
        e.type, e.valeur, e.boitier, e.criteres.texte(),
        e.mpn and f"MPN {e.mpn}", e.farnell and f"Farnell {e.farnell}",
    ]
    return " ".join(m for m in morceaux if m)


class Saisie:
    def __init__(
        self,
        chemin: Path,
        bacs_par_tiroir: int = 42,
        entree: Callable[[str], str] = input,
        sortie: Callable[[str], None] = print,
        rechercher: Optional[Recherche] = None,
        hors_servante: Iterable[str] = ("J",),
    ):
        self.chemin = Path(chemin)
        self.hors_servante = {normaliser_type(t) for t in hors_servante}
        self.bacs_par_tiroir = bacs_par_tiroir
        self.entree = entree
        self.sortie = sortie
        self.rechercher = rechercher
        self.nb_ajouts = 0
        self._colonnes_signalees = False

    # --- Dialogue ------------------------------------------------------------------

    def demander(self, question: str, defaut: str = "") -> str:
        """Entrée = valeur par défaut, « - » = vider le champ."""
        invite = f"{question} [{defaut}]: " if defaut else f"{question}: "
        reponse = self.entree(invite).strip()
        if reponse == "-":
            return ""
        return reponse or defaut

    def oui(self, question: str, defaut: bool = False) -> bool:
        reponse = self.entree(f"{question} [{'Y/n' if defaut else 'y/N'}]: ").strip().lower()
        return defaut if not reponse else reponse.startswith("y")

    # --- Boucle --------------------------------------------------------------------

    def boucle(self) -> int:
        self.sortie(f"Stock file: {self.chemin}")
        while True:
            try:
                saisie = self.demander("\nFarnell code or MPN (Enter to quit)")
                if not saisie:
                    break
                self.traiter(saisie)
            except (EOFError, KeyboardInterrupt):
                self.sortie("\nInterrupted.")
                break
        self.sortie(f"{self.nb_ajouts} line(s) added.")
        return self.nb_ajouts

    def traiter(self, saisie: str) -> Optional[Entree]:
        """Traite un composant ; renvoie la ligne ajoutée, ou None (doublon, abandon, erreur)."""
        inv = charger(self.chemin, self.bacs_par_tiroir)  # relu à chaque fois : édité ailleurs ?

        if est_code_farnell(saisie):
            mpn, farnell = "", saisie
            self.sortie(f"  -> Farnell code {farnell}")
        else:
            mpn, farnell = saisie, ""
            self.sortie(f"  -> MPN {mpn}")

        if self._deja_en_stock(inv, mpn, farnell):  # avant l'API : pas d'appel inutile
            return None
        infos = self._interroger_api(saisie)
        mpn_api = "" if mpn else infos.get("mpn", "")
        farnell_api = "" if farnell else infos.get("farnell", "")
        if self._deja_en_stock(inv, mpn or mpn_api, farnell or farnell_api):
            return None

        type_ = self._demander_type(infos.get("type", ""))
        valeur = self._demander_valeur(type_, infos.get("valeur", ""))
        boitier = self._demander_boitier(infos.get("boitier", ""))
        criteres = self._demander_criteres(inv, type_, infos)
        if not mpn:
            mpn = self.demander("MPN" if mpn_api else "MPN (optional)", mpn_api)
        if not farnell:
            farnell = self.demander(
                "Farnell code" if farnell_api else "Farnell code (optional)", farnell_api
            )
        if self._deja_en_stock(inv, mpn, farnell):
            return None

        identiques = inv.meme_triplet(type_, valeur, boitier)
        if identiques:
            self.sortie("  Identical part (type, value, package) already in stock:")
            for e in identiques:
                self.sortie(f"    {e.bac}: {decrire(e)}")
            if not self.oui("Add a new line anyway?"):
                return None

        bac = self._choisir_bac(inv, type_, valeur)
        if not bac:
            self.sortie("  Cancelled.")
            return None

        ligne = inv.ajouter(inv.nouvelle_entree(bac, type_, valeur, boitier, mpn, farnell, **criteres))
        try:
            inv.sauvegarder()
        except PermissionError:
            self.sortie(
                f"  Could not write {self.chemin.name}: is it open in Excel? "
                "Close it, then enter this part again."
            )
            return None
        except (InventaireModifie, ValueError) as exc:
            self.sortie(f"  {exc} Line not added, enter this part again.")
            return None
        self.nb_ajouts += 1
        try:
            log_additions(self.chemin, [ligne])
        except OSError as exc:
            self.sortie(f"  Line added, but the journal could not be written: {exc}")
        self.sortie(f"  Added: {ligne.bac} | {decrire(ligne)}")
        return ligne

    # --- Étapes --------------------------------------------------------------------

    def _interroger_api(self, saisie: str) -> Dict[str, str]:
        """Infos Farnell pour pré-remplir la saisie ({} si pas d'API ou rien de trouvé)."""
        if not self.rechercher:
            return {}
        try:
            resultat = self.rechercher(saisie)
        except FarnellErreur as exc:
            self.sortie(f"  Farnell API unavailable ({exc}): enter the part by hand.")
            return {}
        if not resultat:
            self.sortie("  Not found at Farnell: enter the part by hand.")
            return {}
        if isinstance(resultat, list):
            self.sortie("  No identical MPN at Farnell. Close ones:")
            for i, candidat in enumerate(resultat, 1):
                self.sortie(f"    {i}. {candidat.get('resume', candidat.get('mpn', ''))}")
            choix = self.demander("Number of the right part (Enter = none)")
            if not (choix.isdigit() and 1 <= int(choix) <= len(resultat)):
                return {}
            infos = resultat[int(choix) - 1]
        else:
            infos = resultat
        if infos.get("resume"):
            self.sortie(f"  Farnell {infos['resume']}")
        if infos.get("description"):
            self.sortie(f"  {infos['description']}")
        return infos

    def _deja_en_stock(self, inv: Inventaire, mpn: str, farnell: str) -> bool:
        existant = inv.doublon(mpn, farnell)
        if existant:
            self.sortie(
                f"  Already in stock: bin {existant.bac} ({decrire(existant)}, "
                f"line {existant.ligne}). Nothing added."
            )
            return True
        return False

    def _demander_type(self, defaut: str) -> str:
        while True:
            t = normaliser_type(self.demander("Type (R, C, L, D, U, Q, Y…)", defaut))
            if t:
                return t
            self.sortie("  The type is required (reference prefix: R, C, U…).")

    def _demander_valeur(self, type_: str, defaut: str) -> str:
        passif = type_ in TYPES_PASSIFS
        while True:
            v = self.demander("Value" if passif else "Value (optional)", defaut)
            if passif and v and parse_valeur(v) is None:
                self.sortie(f"  \"{v}\" is not a readable value (e.g. 4k7, 100n, 2R2).")
                if not self.oui("Keep it as it is?"):
                    continue
            canonique = formater_valeur(v, type_)
            if canonique != v:
                self.sortie(f"  -> {canonique}")
            return canonique

    def _demander_boitier(self, defaut: str) -> str:
        b = self.demander("Package (e.g. 0805, SOT-23, or a KiCad footprint name)", defaut)
        n = normaliser_boitier(b)
        if n != b:
            self.sortie(f"  -> {n}")
        return n

    def _demander_criteres(self, inv: Inventaire, type_: str, infos: Dict[str, str]) -> Dict[str, str]:
        """Tension, tolérance, technologie, puissance (selon le type, facultatives), pré-remplies
        par l'API. Seulement les colonnes présentes dans bacs.csv : l'ajout ne modifie pas
        l'en-tête."""
        voulus = CRITERES_PAR_TYPE.get(type_, ())
        presents = inv.colonnes_criteres()
        absents = [c for c in voulus if c not in presents]
        if absents and not self._colonnes_signalees:
            self.sortie(
                f"  ({self.chemin.name} has no column {', '.join(absents)}: add it "
                "to the first line in a spreadsheet to fill it in.)"
            )
            self._colonnes_signalees = True
        criteres = {}
        for nom in voulus:
            if nom not in presents:
                continue
            question, analyse = _QUESTIONS_CRITERES[nom]
            while True:
                texte = self.demander(f"{question} (optional)", infos.get(nom, ""))
                if texte and analyse and analyse(texte) is None:
                    self.sortie(f"  \"{texte}\" is not readable.")
                    if not self.oui("Keep it as it is?"):
                        continue
                break
            canonique = formater_critere(nom, texte)
            if canonique != texte:
                self.sortie(f"  -> {canonique}")
            criteres[nom] = canonique
        return criteres

    def _choisir_bac(self, inv: Inventaire, type_: str, valeur: str) -> str:
        hors = {normaliser_type(t) for t in inv.types_hors_servante(self.hors_servante)}
        if type_ in hors:  # connecteurs : jamais dans la servante
            propose = inv.bac_hors_servante
        else:
            propose = inv.proposer_bac(type_, valeur) or ""
        if not propose:
            self.sortie("  The cabinet is full: enter a location.")
        while True:
            bac = self.demander("Bin", propose).upper()
            if not bac:
                return ""
            d = decouper_bac(bac)
            if d and d[1] > inv.capacite(d[0]):
                self.sortie(f"  Drawer {d[0]} only has {inv.capacite(d[0])} bins.")
                if not self.oui("Use this bin anyway?"):
                    continue
            occupants = inv.occupants(bac)
            if occupants and est_bac_servante(bac):  # hors servante (CARTE…) : partage normal
                self.sortie(f"  Bin {bac} is already used:")
                for e in occupants:
                    self.sortie(f"    {decrire(e)}")
                if not self.oui("Share this bin?"):
                    continue
            return bac


def main(argv=None) -> int:
    from .config import charger_config

    config = charger_config()
    parser = argparse.ArgumentParser(description="Add parts to bacs.csv")
    parser.add_argument("--csv", type=Path, default=config.chemin_inventaire, help="stock file")
    parser.add_argument("--no-api", "--sans-api", action="store_true", help="do not query Farnell")
    args = parser.parse_args(argv)

    rechercher = None
    if not args.no_api:
        client = client_depuis_config(config)
        if client.disponible:
            rechercher = recherche_pour_ajout(client)
        else:
            print("Farnell API not set up (cle_api in config.ini): enter the parts by hand.")
    print("Enter = the value between [ ], \"-\" = leave empty.")
    Saisie(
        args.csv, config.bacs_par_tiroir, rechercher=rechercher,
        hors_servante=config.prefixes_hors_servante,
    ).boucle()
    return 0


if __name__ == "__main__":
    sys.exit(main())
