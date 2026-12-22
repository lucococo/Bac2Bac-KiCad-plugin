# Bac2Bac KiCad plugin

KiCad PCB-editor plugin, companion of the [Bac2Bac](https://github.com/lucococo/Bac2Bac) desktop app.

For the open board, it finds the bin of every part in the component cabinet and its Farnell order code, then generates:

- an **[InteractiveHtmlBom](https://github.com/openscopeproject/InteractiveHtmlBom)** with extra *Bin*, *Farnell* and *MPN* columns — open it in Bac2Bac to see the BOM, the cabinet and the PCB together;
- a **Farnell BOM** (`.csv`) ready to import into a Farnell basket, quantities multiplied by the number of boards.

The stock list is the same plain CSV file (`bacs.csv`) that Bac2Bac reads and writes. Nothing is ever written to your `.kicad_sch` or `.kicad_pcb`.

## Requirements

- KiCad 10 on Windows.
- The **Interactive Html Bom** plugin, from KiCad's *Plugin and Content Manager*.
- Optional: a free [element14 API key](https://partner.element14.com/) to look up and check Farnell codes. Without a key or a network, the plugin still works with the codes already in your symbols and in `bacs.csv`.

## Installation

1. Download `bac2bac_kicad_plugin-x.y.z.zip` from the [Releases page](https://github.com/lucococo/Bac2Bac-KiCad-plugin/releases/latest) (do not unzip it).
2. In KiCad: *Plugin and Content Manager › Install from File…* and pick the zip.
3. In the PCB editor, the **Bac2Bac KiCad plugin** button appears in the toolbar (otherwise: *Tools › External Plugins › Refresh Plugins*).

## Setup

Click the toolbar button, then **Choose bacs.csv…** and pick your stock file (it can be on a network share or OneDrive, to share it with Bac2Bac and other users).

Settings are stored in `%APPDATA%\bac2bac_kicad\config.ini`, so they survive plugin updates. The settings of version 1.0, in `%APPDATA%\servante_ibom`, are still used if you have them, with their French names. To use the Farnell API, open that file and fill in:

```ini
[farnell]
api_key = <your element14 API key>
store = fr.farnell.com
```

All the settings are described in [`config.example.ini`](config.example.ini): number of boards, output folder, reference prefixes to ignore (`TP`) or to keep out of the cabinet (`J`, connectors), and the paths of iBom and of KiCad's Python if they are not found automatically.

## Usage

1. Save the board (iBom reads the saved `.kicad_pcb`).
2. Click the toolbar button: the window lists every part with its bin, MPN and Farnell code. Parts not found are marked `?`.
3. Set the number of boards and click **Generate**: the files are written to the `bom/` folder next to the board:
   - `<board>_ibom.html` — the iBom, with your own iBom settings kept;
   - `<board>_bom_farnell.csv` — lines with a Farnell code first, then the parts still to be referenced.

### How parts are matched to bins

1. Same MPN (`MPN` field of the symbol, or the value for ICs).
2. Same Farnell code.
3. Same type (reference prefix) + same value + same package. Values are compared numerically (`4k7` = 4700, `100n` = `0.1u` = `100 nF`) and the package is read from the footprint (`C_0603_1608Metric` → `0603`, `LQFP-48_7x7mm_P0.5mm` → `LQFP-48`).
4. Among matching bins, only those compatible with the optional criteria (voltage, tolerance, dielectric, power) are kept, read from the symbol fields or from the value (`100n/50V X7R`, `10k 1% 1/4W`).

5. For parts other than R, C, L…: same type + same value as a line of `bacs.csv` that has no package.

A line found by its MPN or Farnell code is ignored, with a warning, when its type or value is not the one of the part: the code in the symbol was probably copied from another part.

The Bac2Bac app uses the same rules. Both are tested with the same cases, `tests/matching_cases.json`.

### Farnell codes

In order: the `Farnell` field of the symbol, the `farnell` column of the bin, then a search by MPN with the API (in stock, cut tape, smallest minimum order). Existing codes are checked with the API: obsolete or unknown codes are reported and replaced. API answers are cached, so the plugin also works offline.

### Settings shared with the app

The Bac2Bac app keeps the cabinet setup in `bacs.cabinet.json`, next to `bacs.csv`. The plugin reads it: size of each drawer (to suggest a free bin), and which parts are always kept outside the cabinet (connectors). Without this file, the plugin uses `bins_per_drawer` and `outside` of `config.ini`.

Parts added with `add_parts.py` are also written in `bacs.journal.md`, the journal of changes of the app.

## `bacs.csv`

```csv
bin,type,value,package,mpn,farnell,voltage,tolerance,technology,power
A17,C,100n,0603,GRM188R72A104KA35D,1828921,100V,10%,X7R,
A20,R,330R,1206,,,,0.1%,,0.25W
B12,U,,LQFP-48,STM32G431CBT6,3369460,,,,
BOARD,J,USB_C,USB_C_Receptacle,,
```

The last four columns are optional. A location that is not a drawer letter + bin number (`BOARD`, …) is a place outside the cabinet. `;`-separated files (Excel in French) are accepted, and so are the French column names of older files (`bac`, `valeur`, `boitier`, `tension`, `technologie`, `puissance`, with `CARTE` instead of `BOARD`). The plugin only ever **appends** lines to the file, with a `bacs.csv.bak` backup, and refuses to write if the file changed since it was read. See the [Bac2Bac README](https://github.com/lucococo/Bac2Bac#csv-format) for the full format.

### Adding parts after an order

`add_parts.py` adds received parts from the command line: type the Farnell code or the MPN, the API fills in the rest, the script suggests a free bin. It needs only Python 3.11 or newer (not KiCad), run from the plugin folder (`Documents\KiCad\10.0\3rdparty\plugins\fr_bac2bac_kicad`):

```sh
python add_parts.py
```

## Development

- `pytest` from this folder (the folder is a Python package, so clone it as `bac2bac_kicad`: `git clone https://github.com/lucococo/Bac2Bac-KiCad-plugin bac2bac_kicad`; tests do not need KiCad).
- `install.bat` links this folder into KiCad's plugin folder, so edits are picked up after *Refresh Plugins*.
- `build_package.py`, run with KiCad's `python.exe`, builds the Plugin and Content Manager package in `dist/`. The version is `__version__` in `__init__.py`.
- To publish a release, set `__version__`, commit, then `git tag v1.1.0` and `git push origin main v1.1.0`: GitHub Actions runs the tests, builds the package and publishes it.

KiCad 11 will remove the SWIG Python API used to read the footprints: all KiCad access is isolated in `kicad_adapter.py`.

## License

[MIT](LICENSE) © lucococo
