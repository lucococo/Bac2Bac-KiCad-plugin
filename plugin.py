"""KiCad entry point: "Bac2Bac KiCad plugin" button of the PCB editor, and its window.

The button reads the open PCB, looks for each part in bacs.csv and shows the result (parts and
bins, not found, no Farnell code, warnings). "Generate" writes, in the bom/ folder of the project,
<board>_ibom.html (iBom with Bin, Farnell, MPN) and <board>_bom_farnell.csv. The schematic and the
PCB are never changed.
"""

from __future__ import annotations

import os
import threading
import traceback
from pathlib import Path

import pcbnew
import wx

from .bom_export import BomLine, lines_without_code
from .config import Config, load_config, save_stock_path
from .farnell_api import search_url
from .generate import Analysis, Report, analyze, generate, output_paths
from .kicad_adapter import parts_from_board

FOLDER = Path(__file__).resolve().parent
TITLE = "Bac2Bac KiCad plugin"


class Bac2BacPlugin(pcbnew.ActionPlugin):
    def defaults(self):
        self.name = TITLE
        self.category = "BOM"
        self.description = "iBOM with the bin of every part in the component cabinet, and Farnell BOM"
        self.show_toolbar_button = True
        self.icon_file_name = str(FOLDER / "icon.png")
        self.dark_icon_file_name = str(FOLDER / "icon_dark.png")

    def Run(self):
        parent = wx.FindWindowByName("PcbFrame")
        try:
            board = pcbnew.GetBoard()
            config = load_config()
            analysis = analyze(parts_from_board(board), config)
        except Exception:
            wx.MessageBox(
                f"Error during the analysis:\n\n{traceback.format_exc()}",
                TITLE, wx.OK | wx.ICON_ERROR, parent,
            )
            return
        dialog = ResultsDialog(parent, board, config, analysis)
        dialog.ShowModal()
        dialog.Destroy()


# --------------------------------------------------------------------------------------
# Results window
# --------------------------------------------------------------------------------------

_COLUMNS = [("Bin", 90), ("Qty", 45), ("References", 200), ("Value", 100), ("Package", 100),
             ("Ratings", 120), ("MPN", 160), ("Farnell", 80)]

HELP = "Right-click: copy the MPN or search on Farnell  ·  Ctrl+C: copy the MPN  ·  Double-click: search on Farnell"


class ResultsDialog(wx.Dialog):
    def __init__(self, parent, board, config: Config, analysis: Analysis):
        self.pcb = Path(board.GetFileName()) if board.GetFileName() else None
        self.board = board
        self.config = config
        self.analysis = analysis
        self.report: Report = None
        name = self.pcb.stem if self.pcb else "(PCB not saved)"
        super().__init__(
            parent, title=f"{TITLE} – {name}", size=(980, 680),
            style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER,
        )

        root = wx.BoxSizer(wx.VERTICAL)
        self.summary = wx.StaticText(self)
        root.Add(self.summary, 0, wx.ALL, 10)
        self.tabs = wx.Notebook(self)
        root.Add(self.tabs, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
        help_text = wx.StaticText(self, label=HELP)
        help_text.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT))
        root.Add(help_text, 0, wx.LEFT | wx.RIGHT | wx.TOP, 10)

        # Generation
        box = wx.StaticBoxSizer(wx.HORIZONTAL, self, "Generate iBOM + Farnell BOM")
        frame = box.GetStaticBox()
        box.Add(wx.StaticText(frame, label="Number of boards:"), 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        self.board_count = wx.SpinCtrl(frame, min=1, max=10000, initial=max(1, config.board_count))
        box.Add(self.board_count, 0, wx.RIGHT, 15)
        self.with_api = wx.CheckBox(frame, label="Search for the missing Farnell codes (API)")
        self.with_api.SetValue(bool(config.farnell_api_key))
        self.with_api.Enable(bool(config.farnell_api_key))
        if not config.farnell_api_key:
            self.with_api.SetToolTip("No API key in config.ini (section [farnell]).")
        box.Add(self.with_api, 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 15)
        box.AddStretchSpacer()
        self.generate_button = wx.Button(frame, label="Generate")
        self.generate_button.Bind(wx.EVT_BUTTON, self._generate)
        self.generate_button.Enable(self.pcb is not None)
        box.Add(self.generate_button, 0)
        root.Add(box, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.TOP, 10)

        buttons = wx.BoxSizer(wx.HORIZONTAL)
        open_url = wx.Button(self, label="Open bacs.csv")
        open_url.Bind(wx.EVT_BUTTON, lambda e: self._open(self.config.stock_path))
        buttons.Add(open_url, 0, wx.RIGHT, 8)
        choose = wx.Button(self, label="Choose bacs.csv…")
        choose.SetToolTip("Choose the stock file; its path is saved in config.ini.")
        choose.Bind(wx.EVT_BUTTON, self._choose_stock)
        buttons.Add(choose, 0, wx.RIGHT, 8)
        self.ibom_button = wx.Button(self, label="Open the iBOM")
        self.ibom_button.Bind(wx.EVT_BUTTON, lambda e: self._open(self.report.html))
        buttons.Add(self.ibom_button, 0, wx.RIGHT, 8)
        self.folder_button = wx.Button(self, label="Open the bom folder")
        self.folder_button.Bind(wx.EVT_BUTTON, lambda e: self._open(self._output_folder()))
        buttons.Add(self.folder_button, 0, wx.RIGHT, 8)
        buttons.AddStretchSpacer()
        buttons.Add(wx.Button(self, wx.ID_CLOSE, "Close"), 0)
        self.Bind(wx.EVT_BUTTON, lambda e: self.EndModal(wx.ID_CLOSE), id=wx.ID_CLOSE)
        self.SetEscapeId(wx.ID_CLOSE)
        root.Add(buttons, 0, wx.EXPAND | wx.ALL, 10)

        self.SetSizer(root)
        self._fill()
        self.CentreOnParent()

    # --- Content -------------------------------------------------------------------

    def _fill(self):
        """(Re)builds the summary and the tabs (after a generation: Farnell codes were added)."""
        lines = self.analysis.lines
        placed = [l for l in lines if not l.not_placed]
        found_entries = [l for l in placed if l.found]
        not_found = [l for l in placed if not l.found]
        dnp = [l for l in lines if l.not_placed]
        no_code = lines_without_code(lines)
        warnings = [a for l in lines for a in l.warning_texts()]
        n = lambda ls: sum(l.quantity for l in ls)

        outside = [l for l in placed if l.method == "outside"]
        excluded = self.analysis.excluded
        summary = (
            f"{n(placed)} parts to place: {n(found_entries) - n(outside)} found in stock, "
            f"{n(outside)} outside the cabinet ({', '.join(self.analysis.outside_types)}), "
            f"{n(not_found)} not found  ·  {n(dnp)} not placed  ·  {len(warnings)} warning(s)"
        )
        if excluded:
            summary += (
                f"  ·  {len(excluded)} ignored ({', '.join(self.config.excluded_prefixes)}, "
                "not in the iBOM nor the BOM)"
            )
        summary += f"\nStock file: {self.config.stock_path}"
        if not Path(self.config.stock_path).exists():
            summary += "  (not found: empty stock, use \"Choose bacs.csv…\")"
        if self.pcb is None:
            summary += "\nThe PCB is not saved: save it to generate the iBOM."
        elif getattr(self.board, "IsModified", lambda: False)():
            summary += "\nThe PCB has unsaved changes: iBom reads the saved file."
        else:
            summary += "\niBom reads the saved PCB: save your changes before generating."
        self.summary.SetLabel(summary)

        selection = self.tabs.GetSelection()
        self.tabs.DeleteAllPages()
        self.tabs.AddPage(BomList(self.tabs, placed + dnp, self.config.farnell_store),
                             f"Parts ({len(placed) + len(dnp)} lines)")
        self.tabs.AddPage(BomList(self.tabs, not_found, self.config.farnell_store),
                             f"Not found ({n(not_found)})")
        self.tabs.AddPage(BomList(self.tabs, no_code, self.config.farnell_store),
                             f"No Farnell code ({len(no_code)} lines)")
        self.tabs.AddPage(self._warning_list(self.tabs, warnings), f"Warnings ({len(warnings)})")
        if selection != wx.NOT_FOUND:
            self.tabs.SetSelection(selection)
        elif not_found:
            self.tabs.SetSelection(1)

        self.ibom_button.Enable(bool(self.report and self.report.html))
        self.folder_button.Enable(self._output_folder() is not None and self._output_folder().is_dir())
        self.Layout()

    def _warning_list(self, parent, warnings: list) -> wx.ListCtrl:
        list_ctrl = wx.ListCtrl(parent, style=wx.LC_REPORT | wx.LC_HRULES)
        list_ctrl.InsertColumn(0, "Warning", width=900)
        for a in warnings:
            list_ctrl.InsertItem(list_ctrl.GetItemCount(), a)
        list_ctrl.Bind(wx.EVT_KEY_DOWN, lambda e: self._copy_warnings(list_ctrl, e))
        return list_ctrl

    def _copy_warnings(self, list_ctrl, event):
        if event.ControlDown() and event.GetKeyCode() == ord("C"):
            i, texts = list_ctrl.GetFirstSelected(), []
            while i != -1:
                texts.append(list_ctrl.GetItemText(i))
                i = list_ctrl.GetNextSelected(i)
            copy_text("\n".join(texts))
        else:
            event.Skip()

    def _choose_stock(self, _event):
        current = Path(self.config.stock_path)
        with wx.FileDialog(
            self, "Choose the stock file (bacs.csv)",
            defaultDir=str(current.parent if current.parent.is_dir() else FOLDER),
            defaultFile=current.name,
            wildcard="CSV files (*.csv)|*.csv|All files (*.*)|*.*",
            style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST,
        ) as dialog:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = Path(dialog.GetPath())
        try:
            file = save_stock_path(path)
            self.config = load_config()
            self.analysis = analyze(self.analysis.parts, self.config)
        except Exception:
            wx.MessageBox(f"Error:\n\n{traceback.format_exc()}", TITLE, wx.OK | wx.ICON_ERROR, self)
            return
        self.report = None  # the generated iBom matches the previous stock file
        self._fill()
        wx.MessageBox(f"Stock file: {path}\nPath saved in {file}.",
                      TITLE, wx.OK | wx.ICON_INFORMATION, self)

    def _output_folder(self):
        return output_paths(self.pcb, self.config)["folder"] if self.pcb else None

    def _open(self, path):
        if path and Path(path).exists():
            os.startfile(str(path))  # Windows: associated application (spreadsheet, browser…)
        else:
            wx.MessageBox(f"{path} does not exist.", TITLE, wx.OK | wx.ICON_INFORMATION, self)

    # --- Generation ----------------------------------------------------------------

    def _generate(self, _event):
        state = {"message": "Preparing…", "report": None, "error": None}
        board_count = self.board_count.GetValue()
        with_api = self.with_api.GetValue()

        def work():
            try:
                state["report"] = generate(
                    self.pcb, self.analysis, self.config, board_count, with_api,
                    progress=lambda m: state.__setitem__("message", m),
                )
            except Exception:
                state["error"] = traceback.format_exc()

        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        progress = wx.ProgressDialog(
            TITLE, "Preparing…", parent=self, style=wx.PD_APP_MODAL | wx.PD_ELAPSED_TIME | wx.PD_AUTO_HIDE,
        )
        while thread.is_alive():
            progress.Pulse(state["message"])
            wx.MilliSleep(100)
            wx.Yield()
        progress.Destroy()

        if state["error"]:
            wx.MessageBox(f"Error during the generation:\n\n{state['error']}", TITLE, wx.OK | wx.ICON_ERROR, self)
            return
        self.report = state["report"]
        self._fill()
        self._show_report(self.report)

    def _show_report(self, r: Report):
        lines = list(r.messages)
        if r.bom_csv:
            lines.append(f"Farnell BOM: {r.bom_csv}")
        if r.html:
            lines.append(f"iBOM: {r.html}")
        if r.no_code:
            lines.append(f"{len(r.no_code)} line(s) without a Farnell code: see the \"No Farnell code\" tab.")
        icon = wx.ICON_INFORMATION if r.ibom_ok else wx.ICON_WARNING
        message = "\n".join(lines)
        if not r.ibom_ok and r.ibom_output:
            message += "\n\niBom details:\n" + "\n".join(r.ibom_output.splitlines()[-15:])
        if r.html:
            message += "\n\nOpen the iBOM now?"
            if wx.MessageBox(message, TITLE, wx.YES_NO | icon, self) == wx.YES:
                self._open(r.html)
        else:
            wx.MessageBox(message, TITLE, wx.OK | icon, self)


# --------------------------------------------------------------------------------------
# List of BOM lines: copy the MPN, search on Farnell
# --------------------------------------------------------------------------------------


def copy_text(text: str) -> bool:
    """Puts `text` in the clipboard (it stays there after KiCad is closed)."""
    if not text or not wx.TheClipboard.Open():
        return False
    try:
        wx.TheClipboard.SetData(wx.TextDataObject(text))
        wx.TheClipboard.Flush()
    finally:
        wx.TheClipboard.Close()
    return True


class BomList(wx.ListCtrl):
    """Right-click: copy the MPN / Farnell code / line, search on Farnell.
    Ctrl+C: copies the MPN of the selected lines. Double-click: Farnell search."""

    def __init__(self, parent, lines: list, store: str):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_HRULES | wx.LC_VRULES)
        self.lines = lines
        self.store = store
        for i, (title, width) in enumerate(_COLUMNS):
            self.InsertColumn(i, title, width=width)
        red = wx.Colour(200, 40, 40)
        gray = wx.SystemSettings.GetColour(wx.SYS_COLOUR_GRAYTEXT)
        for l in lines:
            l: BomLine
            i = self.InsertItem(self.GetItemCount(), l.bin)
            for col, text in enumerate(
                [str(l.quantity), l.refs_text, l.value, l.package, l.ratings.text(), l.mpn_or_value,
                 l.farnell], start=1
            ):
                self.SetItem(i, col, text)
            if l.not_placed:
                self.SetItemTextColour(i, gray)
            elif not l.found:
                self.SetItemTextColour(i, red)

        self.Bind(wx.EVT_LIST_ITEM_RIGHT_CLICK, self._menu)
        self.Bind(wx.EVT_LIST_ITEM_ACTIVATED, lambda e: self._find())  # double-click, Enter
        self.Bind(wx.EVT_KEY_DOWN, self._on_key)

    def selection(self) -> list:
        lines, i = [], self.GetFirstSelected()
        while i != -1:
            lines.append(self.lines[i])
            i = self.GetNextSelected(i)
        return lines

    def _copy(self, field_name):
        texts = [t for t in (field_name(l) for l in self.selection()) if t]
        if not copy_text("\n".join(texts)):
            wx.Bell()

    def _find(self):
        for l in self.selection()[:5]:  # at most 5 tabs at once
            wx.LaunchDefaultBrowser(search_url(l.search_term, self.store))

    def _on_key(self, event):
        if event.ControlDown() and event.GetKeyCode() == ord("C"):
            self._copy(lambda l: l.mpn_or_value)
        elif event.ControlDown() and event.GetKeyCode() == ord("A"):
            for i in range(self.GetItemCount()):
                self.Select(i)
        else:
            event.Skip()

    def _menu(self, event):
        lines = self.selection()
        if not lines:
            return
        menu = wx.Menu()
        actions = [
            ("Copy the MPN\tCtrl+C", lambda: self._copy(lambda l: l.mpn_or_value),
             any(l.mpn_or_value for l in lines)),
            ("Copy the Farnell code", lambda: self._copy(lambda l: l.farnell), any(l.farnell for l in lines)),
            ("Copy the references", lambda: self._copy(lambda l: l.refs_text), True),
            ("Copy the line", lambda: self._copy(lambda l: l.line_text()), True),
            (None, None, None),
            (f"Search on Farnell: {lines[0].search_term}" if len(lines) == 1
             else "Search on Farnell", self._find, True),
        ]
        for label, action, enabled in actions:
            if label is None:
                menu.AppendSeparator()
                continue
            item = menu.Append(wx.ID_ANY, label)
            item.Enable(enabled)
            self.Bind(wx.EVT_MENU, lambda e, a=action: a(), item)
        self.PopupMenu(menu)
        menu.Destroy()
