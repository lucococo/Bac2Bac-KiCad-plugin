"""Analysis of a PCB and generation of the files (no user interface: works without wx).

1. analyze(): finds each part in bacs.csv and groups them into BOM lines;
2. generate(): missing Farnell codes (API), <board>_bom_farnell.csv, extra data for iBom, then
   <board>_ibom.html with iBom.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Optional

from .bom_export import (
    BomLine,
    fill_farnell,
    write_farnell_bom,
    write_extra_data,
    group_parts,
    lines_without_code,
    check_farnell,
)
from .config import Config
from .stock import load_stock
from .matching import Part, normalize_type


@dataclass
class Analysis:
    parts: List[Part]
    lines: List[BomLine]
    excluded: List[Part] = field(default_factory=list)  # test points… (config.ini)
    outside_types: tuple = ()  # types never kept in the drawers

    @property
    def fields_by_ref(self) -> Dict[str, Dict[str, str]]:
        return {c.ref: c.fields for c in self.parts}


def analyze(parts: List[Part], config: Config) -> Analysis:
    """Finds the bins of the parts; those with an excluded prefix (TP…) are set aside."""
    excluded_types = {normalize_type(p) for p in config.excluded_prefixes}
    kept = [c for c in parts if c.type not in excluded_types]
    excluded = [c for c in parts if c.type in excluded_types]
    stock = load_stock(config.stock_path, config.bins_per_drawer)
    index = stock.index(config.outside_prefixes)
    return Analysis(kept, group_parts(index.find_all(kept)), excluded,
                   stock.outside_types(config.outside_prefixes))


@dataclass
class Report:
    bom_csv: Optional[Path] = None
    extra_data: Optional[Path] = None
    html: Optional[Path] = None
    ibom_ok: bool = False
    ibom_output: str = ""
    messages: List[str] = field(default_factory=list)
    no_code: List[BomLine] = field(default_factory=list)


def output_paths(pcb: Path, config: Config) -> Dict[str, Path]:
    folder = Path(config.output_folder)
    if not folder.is_absolute():
        folder = pcb.parent / folder
    name = pcb.stem
    return {
        "folder": folder,
        "ibom": folder / f"{name}_ibom.html",
        "bom_csv": folder / f"{name}_bom_farnell.csv",
        "extra_data": folder / f"{name}_bins.xml",
    }


def generate(
    pcb: Path,
    analysis: Analysis,
    config: Config,
    board_count: int = 1,
    use_api: bool = True,
    with_ibom: bool = True,
    progress: Callable[[str], None] = lambda message: None,
) -> Report:
    """Writes the files in the output folder; never changes the PCB nor the schematic."""
    from .farnell_api import client_from_config
    from .run_ibom import IbomError, ibom_command, run_ibom, find_ibom, find_python

    pcb = Path(pcb)
    report = Report()
    outputs = output_paths(pcb, config)
    outputs["folder"].mkdir(parents=True, exist_ok=True)

    if use_api:
        client = client_from_config(config)
        if client.available:
            progress("Checking the existing Farnell codes…")
            report.messages += check_farnell(analysis.lines, client.check_code)
            progress("Searching for the missing Farnell codes…")

            report.messages += fill_farnell(analysis.lines, client.code_for_mpn)
        else:
            report.messages.append("Farnell API not set up: missing codes not searched.")
    report.no_code = lines_without_code(analysis.lines)

    progress("Writing the Farnell BOM…")
    n = write_farnell_bom(outputs["bom_csv"], analysis.lines, board_count)
    report.bom_csv = outputs["bom_csv"]
    report.messages.append(f"Farnell BOM: {n} lines, quantities for {board_count} board(s).")

    write_extra_data(outputs["extra_data"], analysis.lines, analysis.fields_by_ref)
    report.extra_data = outputs["extra_data"]

    if with_ibom:
        progress("Generating the iBOM…")
        try:
            command = ibom_command(
                find_python(config.kicad_python),
                find_ibom(config.ibom_path),
                pcb,
                outputs["extra_data"],
                outputs["folder"],
                outputs["ibom"].stem,
                config.excluded_prefixes,
            )
        except IbomError as exc:
            report.messages.append(str(exc))
            return report
        report.ibom_ok, report.ibom_output = run_ibom(command)
        if report.ibom_ok and outputs["ibom"].is_file():
            report.html = outputs["ibom"]
        else:
            report.ibom_ok = False
            report.messages.append("iBom failed (see the details).")
    return report
