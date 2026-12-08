"""Point d'entrée KiCad : bouton « Bac2Bac KiCad plugin » de l'éditeur de PCB et sa fenêtre.

Le bouton lit le PCB ouvert, cherche chaque composant dans bacs.csv et affiche le résultat
(composants et bacs, non trouvés, à référencer, alertes). « Générer » produit, dans le
dossier bom/ du projet, <projet>_ibom.html (iBom avec Bac, Farnell, MPN) et
<projet>_bom_farnell.csv. Ni le schéma ni le PCB ne sont modifiés.
"""

from __future__ import annotations

import os
import threading
import traceback
from pathlib import Path

import pcbnew
import wx

from .bom_export import LigneBom, lignes_a_referencer
from .config import Config, charger_config, enregistrer_chemin_inventaire
from .farnell_api import url_recherche
from .generation import Analyse, Rapport, analyser, generer, noms_sorties
from .kicad_adapter import composants_depuis_board

DOSSIER = Path(__file__).resolve().parent
TITRE = "Bac2Bac KiCad plugin"


class ServanteIbomPlugin(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = TITRE
        self.category = "BOM"
        self.description = "iBom avec le bac de chaque composant dans la servante CMS et BOM Farnell"
        self.show_toolbar_button = True
        self.icon_file_name = str(DOSSIER / "icon.png")
        self.dark_icon_file_name = str(DOSSIER / "icon_dark.png")

    def Run(self):
        parent = wx.FindWindowByName("PcbFrame")
        try:
            board = pcbnew.GetBoard()
            config = charger_config()
            analyse = analyser(composants_depuis_board(board), config)
        except Exception:
            wx.MessageBox(
                f"Erreur pendant l'analyse :\n\n{traceback.format_exc()}",
                TITRE, wx.OK | wx.ICON_ERROR, parent,
            )
            return
        dialogue = DialogueResultats(parent, board, config, analyse)
        dialogue.ShowModal()
        dialogue.Destroy()


# --------------------------------------------------------------------------------------
# Fenêtre de résultats
# --------------------------------------------------------------------------------------

_COLONNES = [("Bac", 90), ("Qté", 45), ("Références", 200), ("Valeur", 100), ("Boîtier", 100),
             ("Critères", 120), ("MPN", 160), ("Farnell", 80)]

AIDE = "Clic droit : copier le MPN ou chercher sur Farnell  ·  Ctrl+C : copier le MPN  ·  Double-clic : chercher sur Farnell"


class DialogueResultats(wx.Dialog):
    def __init__(self, parent, board, config: Config, analyse: Analyse):
        self.pcb = Path(board.GetFileName()) if board.GetFileName() else None
        self.board = board
        self.config = config
        self.analyse = analyse
        self.rapport: Rapport = None
        nom = self.pcb.stem if self.pcb else "(PCB non enregistré)"
        super().__init__(
            parent, title=f"{TITRE} – {nom}", size=(980, 680),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )

        racine = wx.BoxSizer(wx.VERTICAL)
        self.resume = wx.StaticText(self)
        racine.Add(self.resume, 0, wx.ALL, 10)
        self.onglets = wx.Notebook(self)
        racine.Add(self.onglets, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        aide = wx.StaticText(self, label=AIDE)
        aide.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
        racine.Add(aide, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        # Génération
        boite = wx.StaticBoxSizer(wx.HORIZONTAL, self, "Générer iBom + BOM Farnell")
        cadre = boite.GetStaticBox()
        boite.Add(wx.StaticText(cadre, label="Nombre de cartes :"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.nb_cartes = wx.SpinCtrl(cadre, min=1, max=10000, initial=max(1, config.nombre_cartes))
        boite.Add(self.nb_cartes, 0, wx.RIGHT, 15)
        self.avec_api = wx.CheckBox(cadre, label="Chercher les codes Farnell manquants (API)")
        self.avec_api.SetValue(bool(config.cle_api_farnell))
        self.avec_api.Enable(bool(config.cle_api_farnell))
        if not config.cle_api_farnell:
            self.avec_api.SetToolTip("Pas de clé API dans config.ini (section [farnell]).")
        boite.Add(self.avec_api, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 15)
        boite.AddStretchSpacer()
        self.bouton_generer = wx.Button(cadre, label="Générer")
        self.bouton_generer.Bind(wx.EVT_BUTTON, self._generer)
        self.bouton_generer.Enable(self.pcb is not None)
        boite.Add(self.bouton_generer, 0)
        racine.Add(boite, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

        boutons = wx.BoxSizer(wx.HORIZONTAL)
        ouvrir = wx.Button(self, label="Ouvrir bacs.csv")
        ouvrir.Bind(wx.EVT_BUTTON, lambda e: self._ouvrir(self.config.chemin_inventaire))
        boutons.Add(ouvrir, 0, wx.RIGHT, 8)
        choisir = wx.Button(self, label="Choisir bacs.csv…")
        choisir.SetToolTip("Choisir le fichier d'inventaire ; le chemin est enregistré dans config.ini.")
        choisir.Bind(wx.EVT_BUTTON, self._choisir_inventaire)
        boutons.Add(choisir, 0, wx.RIGHT, 8)
        self.bouton_ibom = wx.Button(self, label="Ouvrir l'iBom")
        self.bouton_ibom.Bind(wx.EVT_BUTTON, lambda e: self._ouvrir(self.rapport.html))
        boutons.Add(self.bouton_ibom, 0, wx.RIGHT, 8)
        self.bouton_dossier = wx.Button(self, label="Ouvrir le dossier bom")
        self.bouton_dossier.Bind(wx.EVT_BUTTON, lambda e: self._ouvrir(self._dossier_sortie()))
        boutons.Add(self.bouton_dossier, 0, wx.RIGHT, 8)
        boutons.AddStretchSpacer()
        boutons.Add(wx.Button(self, wx.ID_CLOSE, "Fermer"), 0)
        self.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE), id=wx.ID_CLOSE)
        self.SetEscapeId(wx.ID_CLOSE)
        racine.Add(boutons, 0, wx.EXPAND | wx.ALL, 10)

        self.SetSizer(racine)
        self._remplir()
        self.CentreOnParent()

    # --- Contenu -------------------------------------------------------------------

    def _remplir(self):
        """(Re)construit le résumé et les onglets (après génération : codes Farnell ajoutés)."""
        lignes = self.analyse.lignes
        montes = [l for l in lignes if not l.non_monte]
        trouves = [l for l in montes if l.trouve]
        manquants = [l for l in montes if not l.trouve]
        dnp = [l for l in lignes if l.non_monte]
        a_referencer = lignes_a_referencer(lignes)
        alertes = [a for l in lignes for a in l.alertes_texte()]
        n = lambda ls: sum(l.quantite for l in ls)

        hors = [l for l in montes if l.methode == "hors_servante"]
        exclus = self.analyse.exclus
        resume = (
            f"{n(montes)} composants à monter : {n(trouves) - n(hors)} trouvés dans l'inventaire, "
            f"{n(hors)} hors servante ({', '.join(self.config.prefixes_hors_servante)}), "
            f"{n(manquants)} non trouvés  ·  {n(dnp)} non montés  ·  {len(alertes)} alerte(s)"
        )
        if exclus:
            resume += (
                f"  ·  {len(exclus)} ignorés ({', '.join(self.config.prefixes_exclus)}, "
                "absents de l'iBom et de la BOM)"
            )
        resume += f"\nInventaire : {self.config.chemin_inventaire}"
        if not Path(self.config.chemin_inventaire).exists():
            resume += "  (introuvable : inventaire vide, utilisez « Choisir bacs.csv… »)"
        if self.pcb is None:
            resume += "\nLe PCB n'est pas enregistré : enregistrez-le pour pouvoir générer l'iBom."
        elif getattr(self.board, "IsModified", lambda: False)():
            resume += "\nLe PCB a des modifications non enregistrées : iBom lit le fichier enregistré."
        else:
            resume += "\niBom lit le PCB enregistré : enregistrez vos modifications avant de générer."
        self.resume.SetLabel(resume)

        selection = self.onglets.GetSelection()
        self.onglets.DeleteAllPages()
        self.onglets.AddPage(ListeBom(self.onglets, montes + dnp, self.config.magasin_farnell),
                             f"Composants ({len(montes) + len(dnp)} lignes)")
        self.onglets.AddPage(ListeBom(self.onglets, manquants, self.config.magasin_farnell),
                             f"Non trouvés ({n(manquants)})")
        self.onglets.AddPage(ListeBom(self.onglets, a_referencer, self.config.magasin_farnell),
                             f"À référencer ({len(a_referencer)} lignes)")
        self.onglets.AddPage(self._liste_alertes(self.onglets, alertes), f"Alertes ({len(alertes)})")
        if selection != wx.NOT_FOUND:
            self.onglets.SetSelection(selection)
        elif manquants:
            self.onglets.SetSelection(1)

        self.bouton_ibom.Enable(bool(self.rapport and self.rapport.html))
        self.bouton_dossier.Enable(self._dossier_sortie() is not None and self._dossier_sortie().is_dir())
        self.Layout()

    def _liste_alertes(self, parent, alertes: list) -> wx.ListCtrl:
        liste = wx.ListCtrl(parent, style=wx.LC_REPORT | wx.LC_HRULES)
        liste.InsertColumn(0, "Alerte", width=900)
        for a in alertes:
            liste.InsertItem(liste.GetItemCount(), a)
        liste.Bind(wx.EVT_KEY_DOWN, lambda e: self._copier_alertes(liste, e))
        return liste

    def _copier_alertes(self, liste, event):
        if event.ControlDown() and event.GetKeyCode() == ord("C"):
            i, textes = liste.GetFirstSelected(), []
            while i != -1:
                textes.append(liste.GetItemText(i))
                i = liste.GetNextSelected(i)
            copier("\n".join(textes))
        else:
            event.Skip()

    def _choisir_inventaire(self, _event):
        actuel = Path(self.config.chemin_inventaire)
        with wx.FileDialog(
            self, "Choisir le fichier d'inventaire (bacs.csv)",
            defaultDir=str(actuel.parent if actuel.parent.is_dir() else DOSSIER),
            defaultFile=actuel.name,
            wildcard="Fichiers CSV (*.csv)|*.csv|Tous les fichiers (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dialogue:
            if dialogue.ShowModal() != wx.ID_OK:
                return
            chemin = Path(dialogue.GetPath())
        try:
            fichier = enregistrer_chemin_inventaire(chemin)
            self.config = charger_config()
            self.analyse = analyser(self.analyse.composants, self.config)
        except Exception:
            wx.MessageBox(f"Erreur :\n\n{traceback.format_exc()}", TITRE, wx.OK | wx.ICON_ERROR, self)
            return
        self.rapport = None  # l'iBom généré correspond à l'ancien inventaire
        self._remplir()
        wx.MessageBox(f"Inventaire : {chemin}\nChemin enregistré dans {fichier}.",
                      TITRE, wx.OK | wx.ICON_INFORMATION, self)

    def _dossier_sortie(self):
        return noms_sorties(self.pcb, self.config)["dossier"] if self.pcb else None

    def _ouvrir(self, chemin):
        if chemin and Path(chemin).exists():
            os.startfile(str(chemin))  # Windows : application associée (tableur, navigateur…)
        else:
            wx.MessageBox(f"{chemin} n'existe pas.", TITRE, wx.OK | wx.ICON_INFORMATION, self)

    # --- Génération ----------------------------------------------------------------

    def _generer(self, _event):
        etat = {"message": "Préparation…", "rapport": None, "erreur": None}
        nombre_cartes = self.nb_cartes.GetValue()
        avec_api = self.avec_api.GetValue()

        def travail():
            try:
                etat["rapport"] = generer(
                    self.pcb, self.analyse, self.config, nombre_cartes, avec_api,
                    progression=lambda m: etat.__setitem__("message", m),
                )
            except Exception:
                etat["erreur"] = traceback.format_exc()

        fil = threading.Thread(target=travail, daemon=True)
        fil.start()
        progression = wx.ProgressDialog(
            TITRE, "Préparation…", parent=self, style=wx.PD_APP_MODAL | wx.PD_ELAPSED_TIME | wx.PD_AUTO_HIDE,
        )
        while fil.is_alive():
            progression.Pulse(etat["message"])
            wx.MilliSleep(100)
            wx.Yield()
        progression.Destroy()

        if etat["erreur"]:
            wx.MessageBox(f"Erreur pendant la génération :\n\n{etat['erreur']}", TITRE, wx.OK | wx.ICON_ERROR, self)
            return
        self.rapport = etat["rapport"]
        self._remplir()
        self._afficher_rapport(self.rapport)

    def _afficher_rapport(self, r: Rapport):
        lignes = list(r.messages)
        if r.bom_csv:
            lignes.append(f"BOM Farnell : {r.bom_csv}")
        if r.html:
            lignes.append(f"iBom : {r.html}")
        if r.a_referencer:
            lignes.append(f"{len(r.a_referencer)} ligne(s) sans code Farnell : voir l'onglet « À référencer ».")
        icone = wx.ICON_INFORMATION if r.ibom_ok else wx.ICON_WARNING
        message = "\n".join(lignes)
        if not r.ibom_ok and r.sortie_ibom:
            message += "\n\nDétail iBom :\n" + "\n".join(r.sortie_ibom.splitlines()[-15:])
        if r.html:
            message += "\n\nOuvrir l'iBom maintenant ?"
            if wx.MessageBox(message, TITRE, wx.YES_NO | icone, self) == wx.YES:
                self._ouvrir(r.html)
        else:
            wx.MessageBox(message, TITRE, wx.OK | icone, self)


# --------------------------------------------------------------------------------------
# Liste des lignes de BOM : copier le MPN, chercher sur Farnell
# --------------------------------------------------------------------------------------


def copier(texte: str) -> bool:
    """Met `texte` dans le presse-papiers (il y reste après la fermeture de KiCad)."""
    if not texte or not wx.TheClipboard.Open():
        return False
    try:
        wx.TheClipboard.SetData(wx.TextDataObject(texte))
        wx.TheClipboard.Flush()
    finally:
        wx.TheClipboard.Close()
    return True


class ListeBom(wx.ListCtrl):
    """Clic droit : copier MPN / code Farnell / ligne, chercher sur Farnell.
    Ctrl+C : copie le MPN des lignes sélectionnées. Double-clic : recherche Farnell."""

    def __init__(self, parent, lignes: list, magasin: str):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_HRULES | wx.LC_VRULES)
        self.lignes = lignes
        self.magasin = magasin
        for i, (titre, largeur) in enumerate(_COLONNES):
            self.InsertColumn(i, titre, width=largeur)
        rouge = wx.Colour(200, 40, 40)
        gris = wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT)
        for l in lignes:
            l: LigneBom
            i = self.InsertItem(self.GetItemCount(), l.bac)
            for col, texte in enumerate(
                [str(l.quantite), l.refs_texte, l.valeur, l.boitier, l.criteres.texte(), l.mpn_ou_valeur,
                 l.farnell], start=1
            ):
                self.SetItem(i, col, texte)
            if l.non_monte:
                self.SetItemTextColour(i, gris)
            elif not l.trouve:
                self.SetItemTextColour(i, rouge)

        self.Bind(wx.EVT_LIST_ITEM_RIGHT_CLICK, self._menu)
        self.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self._chercher())  # double-clic, Entrée
        self.Bind(wx.EVT_KEY_DOWN, self._touche)

    def selection(self) -> list:
        lignes, i = [], self.GetFirstSelected()
        while i != -1:
            lignes.append(self.lignes[i])
            i = self.GetNextSelected(i)
        return lignes

    def _copier(self, champ):
        textes = [t for t in (champ(l) for l in self.selection()) if t]
        if not copier("\n".join(textes)):
            wx.Bell()

    def _chercher(self):
        for l in self.selection()[:5]:  # pas plus de 5 onglets d'un coup
            wx.LaunchDefaultBrowser(url_recherche(l.terme_recherche, self.magasin))

    def _touche(self, event):
        if event.ControlDown() and event.GetKeyCode() == ord("C"):
            self._copier(lambda l: l.mpn_ou_valeur)
        elif event.ControlDown() and event.GetKeyCode() == ord("A"):
            for i in range(self.GetItemCount()):
                self.Select(i)
        else:
            event.Skip()

    def _menu(self, event):
        lignes = self.selection()
        if not lignes:
            return
        menu = wx.Menu()
        actions = [
            ("Copier le MPN\tCtrl+C", lambda: self._copier(lambda l: l.mpn_ou_valeur),
             any(l.mpn_ou_valeur for l in lignes)),
            ("Copier le code Farnell", lambda: self._copier(lambda l: l.farnell), any(l.farnell for l in lignes)),
            ("Copier les références", lambda: self._copier(lambda l: l.refs_texte), True),
            ("Copier la ligne", lambda: self._copier(lambda l: l.texte_ligne()), True),
            (None, None, None),
            (f"Chercher sur Farnell : {lignes[0].terme_recherche}" if len(lignes) == 1
             else "Chercher sur Farnell", self._chercher, True),
        ]
        for libelle, action, actif in actions:
            if libelle is None:
                menu.AppendSeparator()
                continue
            item = menu.Append(wx.ID_ANY, libelle)
            item.Enable(actif)
            self.Bind(wx.EVT_MENU, lambda e, a=action: a(), item)
        self.PopupMenu(menu)
        menu.Destroy()
