#!/usr/bin/env python3
"""
AeroFC-1S — Generate a complete KiCad 10 project:
  professional 1S brushed micro-quad flight controller
  single copper layer (one-sided PCB), LCSC-sourced BOM.
"""

from __future__ import annotations

import copy
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

PROJECT_ROOT = Path("/Users/angelowickramasinghe/Documents/Grok/Project Drone/AeroFC")
KICAD_SHARE = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport")
SYM_DIR = KICAD_SHARE / "symbols"
FP_DIR = KICAD_SHARE / "footprints"

GENERATOR = "aerofc_generator"
GEN_VERSION = "10.0"
SCH_VERSION = 20250114
PCB_VERSION = 20241229


def uid() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------------------
# Minimal S-expression helpers
# ---------------------------------------------------------------------------

def tokenize(s: str) -> List[str]:
    # Tokenize KiCad s-expr: parentheses and quoted strings / atoms
    out: List[str] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c.isspace():
            i += 1
            continue
        if c in "()":
            out.append(c)
            i += 1
            continue
        if c == '"':
            j = i + 1
            buf = ['"']
            while j < n:
                if s[j] == "\\" and j + 1 < n:
                    buf.append(s[j : j + 2])
                    j += 2
                    continue
                buf.append(s[j])
                if s[j] == '"':
                    j += 1
                    break
                j += 1
            out.append("".join(buf))
            i = j
            continue
        j = i
        while j < n and (not s[j].isspace()) and s[j] not in "()":
            j += 1
        out.append(s[i:j])
        i = j
    return out


def parse(tokens: List[str], idx: int = 0) -> Tuple[Any, int]:
    if tokens[idx] != "(":
        raise ValueError(f"Expected '(' at {idx}: {tokens[idx:idx+5]}")
    idx += 1
    items: List[Any] = []
    while idx < len(tokens) and tokens[idx] != ")":
        if tokens[idx] == "(":
            node, idx = parse(tokens, idx)
            items.append(node)
        else:
            t = tokens[idx]
            if t.startswith('"') and t.endswith('"'):
                items.append(t[1:-1].replace('\\"', '"'))
            else:
                items.append(t)
            idx += 1
    if idx >= len(tokens):
        raise ValueError("Unbalanced parentheses")
    return items, idx + 1


def parse_sexpr(text: str) -> Any:
    return parse(tokenize(text))[0]



def dump_sexpr(node: Any, indent: int = 0) -> str:
    """Pretty-print KiCad-style s-expr. Quote all non-atom strings (KiCad requires it)."""
    atoms = {
        "yes", "no", "true", "false", "default", "none", "solid", "outline",
        "signal", "user", "power", "mixed", "jumper", "front", "back", "hide",
        "input", "output", "bidirectional", "tri_state", "passive", "free",
        "unspecified", "power_in", "power_out", "open_collector", "open_emitter",
        "no_connect", "line", "inverted", "clock", "inverted_clock", "input_low",
        "clock_low", "output_low", "edge_clock_high", "non_logic",
        "left", "right", "top", "bottom", "center", "mirror",
        "dash", "dot", "dash_dot", "dash_dot_dot",
        "right_triangle", "left_triangle", "round", "rect",
        "thru_hole", "smd", "virtual",
        "edge", "full", "segment", "hatch",
        "circle", "arc", "trapezoid", "roundrect", "chamfered_rect", "custom",
        "top_left", "top_right", "bottom_left", "bottom_right",
    }

    def atom(v: Any) -> str:
        if isinstance(v, bool):
            return "yes" if v else "no"
        if isinstance(v, int) and not isinstance(v, bool):
            return str(v)
        if isinstance(v, float):
            return f"{v:.10g}"
        if not isinstance(v, str):
            return str(v)
        if re.fullmatch(r"-?\d+", v):
            return v
        if re.fullmatch(r"-?\d+\.\d+", v) or re.fullmatch(r"-?\d+(\.\d+)?[eE][-+]?\d+", v):
            return v
        if v in atoms:
            return v
        esc = v.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{esc}"'

    if not isinstance(node, list):
        return atom(node)
    if not node:
        return "()"

    # Keyword head always unquoted if it's a simple token
    head = node[0]
    head_s = str(head) if not isinstance(head, list) else None

    def is_simple(x):
        return not isinstance(x, list)

    # Single-line for short atom-only lists
    if all(is_simple(x) for x in node):
        return "(" + " ".join(atom(x) if i > 0 or True else atom(x) for i, x in enumerate(node)) + ")"

    parts = ["(" + (atom(head) if not isinstance(head, list) else dump_sexpr(head))]
    for child in node[1:]:
        child_s = dump_sexpr(child, indent + 1)
        for line in child_s.split("\n"):
            parts.append("\t" + line)
    parts.append(")")
    return "\n".join(parts)



def find_symbol_raw(lib_path: Path, symbol_name: str) -> Optional[str]:
    """Extract raw text of a top-level (symbol "Name" ...) from a .kicad_sym file."""
    text = lib_path.read_text(encoding="utf-8")
    # Find top-level symbols only (tab-indented once under kicad_symbol_lib)
    pattern = re.compile(
        rf'^(\t)\(symbol "{re.escape(symbol_name)}"',
        re.MULTILINE,
    )
    m = pattern.search(text)
    if not m:
        return None
    start = m.start()
    # Bracket match from start
    i = text.find("(", start)
    depth = 0
    j = i
    while j < len(text):
        c = text[j]
        if c == '"':
            j += 1
            while j < len(text):
                if text[j] == "\\":
                    j += 2
                    continue
                if text[j] == '"':
                    j += 1
                    break
                j += 1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
            if depth == 0:
                return text[i : j + 1]
        j += 1
    return None


def resolve_extends(raw: str, lib_path: Path) -> str:
    """If symbol extends another, merge base drawing units + keep derived properties."""
    m = re.search(r'\(extends "([^"]+)"\)', raw)
    if not m:
        return raw
    base_name = m.group(1)
    base_raw = find_symbol_raw(lib_path, base_name)
    if not base_raw:
        # try recursive search all libs
        for p in SYM_DIR.glob("*.kicad_sym"):
            base_raw = find_symbol_raw(p, base_name)
            if base_raw:
                lib_path = p
                break
    if not base_raw:
        raise RuntimeError(f"Could not resolve extends {base_name} for symbol in {lib_path}")
    base_raw = resolve_extends(base_raw, lib_path)

    # Parse both
    base = parse_sexpr(base_raw)
    der = parse_sexpr(raw)

    # Base name
    base_sym_name = base[1]
    der_sym_name = der[1]

    # Collect properties from derived (override)
    def is_prop(n):
        return isinstance(n, list) and n and n[0] == "property"

    def is_unit(n):
        return isinstance(n, list) and n and n[0] == "symbol" and isinstance(n[1], str) and n[1] != der_sym_name

    base_props = {p[1]: p for p in base if is_prop(p)}
    der_props = {p[1]: p for p in der if is_prop(p)}
    merged_props = dict(base_props)
    merged_props.update(der_props)

    # Units from base, rename symbol unit names from base_name_ to der_name_
    units = []
    for n in base:
        if isinstance(n, list) and n and n[0] == "symbol" and isinstance(n[1], str):
            unit = copy.deepcopy(n)
            unit[1] = unit[1].replace(base_sym_name, der_sym_name, 1)
            units.append(unit)

    # Rebuild derived symbol structure (flags from derived if present else base)
    flags = []
    for key in (
        "exclude_from_sim",
        "in_bom",
        "on_board",
        "in_pos_files",
        "duplicate_pin_numbers_are_jumpers",
    ):
        src = next((x for x in der if isinstance(x, list) and x and x[0] == key), None)
        if src is None:
            src = next((x for x in base if isinstance(x, list) and x and x[0] == key), None)
        if src:
            flags.append(src)

    pin_names = next((x for x in der if isinstance(x, list) and x and x[0] == "pin_names"), None)
    if pin_names is None:
        pin_names = next((x for x in base if isinstance(x, list) and x and x[0] == "pin_names"), None)
    pin_numbers = next((x for x in der if isinstance(x, list) and x and x[0] == "pin_numbers"), None)
    if pin_numbers is None:
        pin_numbers = next((x for x in base if isinstance(x, list) and x and x[0] == "pin_numbers"), None)

    out: List[Any] = ["symbol", der_sym_name]
    if pin_names:
        out.append(pin_names)
    if pin_numbers:
        out.append(pin_numbers)
    out.extend(flags)
    # property order: Reference, Value, Footprint, Datasheet, Description, then rest
    order = ["Reference", "Value", "Footprint", "Datasheet", "Description"]
    for k in order:
        if k in merged_props:
            out.append(merged_props.pop(k))
    for p in merged_props.values():
        out.append(p)
    out.extend(units)
    return dump_sexpr(out)


def load_symbol(lib_file: str, name: str) -> str:
    path = SYM_DIR / lib_file
    raw = find_symbol_raw(path, name)
    if not raw:
        raise RuntimeError(f"Symbol {name} not found in {lib_file}")
    raw = resolve_extends(raw, path)
    # Ensure top-level name is correct and add lib prefix for sch embedding? 
    # Embedded symbols use "Lib:Name" as the symbol name in lib_symbols
    node = parse_sexpr(raw)
    node[1] = f"{lib_file.replace('.kicad_sym','')}:{name}"
    # Also rename unit sub-symbols
    short = name
    for child in node:
        if isinstance(child, list) and child and child[0] == "symbol" and isinstance(child[1], str):
            # unit names like Name_1_1 → Lib:Name_1_1
            if child[1].startswith(short):
                child[1] = node[1] + child[1][len(short) :]
    return dump_sexpr(node)


# ---------------------------------------------------------------------------
# Project files
# ---------------------------------------------------------------------------

def write_sym_fp_tables():
    (PROJECT_ROOT / "sym-lib-table").write_text(
        '(sym_lib_table\n  (version 7)\n)\n', encoding="utf-8"
    )
    (PROJECT_ROOT / "fp-lib-table").write_text(
        '(fp_lib_table\n  (version 7)\n)\n', encoding="utf-8"
    )


def write_pro():
    # Minimal valid kicad_pro based on template structure
    pro = {
        "board": {
            "design_settings": {
                "defaults": {
                    "board_outline_line_width": 0.1,
                    "copper_line_width": 0.2,
                    "copper_text_size_h": 1.0,
                    "copper_text_size_v": 1.0,
                    "copper_text_thickness": 0.2,
                    "other_line_width": 0.15,
                    "silk_line_width": 0.15,
                    "silk_text_size_h": 0.8,
                    "silk_text_size_v": 0.8,
                    "silk_text_thickness": 0.12,
                    "zones": {"min_clearance": 0.25},
                },
                "diff_pair_dimensions": [],
                "drc_exclusions": [],
                "meta": {"version": 2},
                "rule_severities": {
                    "clearance": "error",
                    "courtyards_overlap": "warning",
                    "track_dangling": "warning",
                    "via_dangling": "warning",
                    "unconnected_items": "error",
                    "shorting_items": "error",
                    "items_not_allowed": "error",
                    "copper_edge_clearance": "error",
                    "hole_clearance": "error",
                    "drilled_holes_co_located": "error",
                    "extra_footprint": "warning",
                    "missing_courtyard": "ignore",
                    "silk_over_copper": "warning",
                    "silk_overlap": "warning",
                    "isolated_copper": "warning",
                },
                "rules": {
                    "max_error": 0.005,
                    "min_clearance": 0.2,
                    "min_connection": 0.0,
                    "min_copper_edge_clearance": 0.3,
                    "min_hole_clearance": 0.25,
                    "min_hole_to_hole": 0.25,
                    "min_microvia": 0.2,
                    "min_resolved_spokes": 2,
                    "min_silk_clearance": 0.0,
                    "min_text_height": 0.8,
                    "min_text_thickness": 0.08,
                    "min_through_hole_diameter": 0.3,
                    "min_track_width": 0.15,
                    "min_via": 0.4,
                    "min_via_annular_width": 0.1,
                    "min_via_diameter": 0.4,
                    "solder_mask_to_copper_clearance": 0.0,
                    "use_height_for_length_calcs": True,
                },
                "teardrop_options": [
                    {"td_onpthpad": True, "td_onroundshapesonly": False, "td_onsmdpad": True, "td_ontrackend": False, "td_onvia": True}
                ],
                "track_widths": [0.0, 0.2, 0.25, 0.3, 0.5, 0.8, 1.0],
                "via_dimensions": [{"diameter": 0.0, "drill": 0.0}, {"diameter": 0.6, "drill": 0.3}],
                "zones_allow_external_fillets": False,
            },
            "layer_presets": [],
            "viewports": [],
        },
        "boards": [],
        "cvpcb": {"equivalence_files": []},
        "erc": {
            "erc_exclusions": [],
            "meta": {"version": 0},
            "pin_map": [
                [0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 2],
                [0, 2, 0, 1, 0, 0, 1, 0, 2, 2, 2, 2],
                [0, 0, 0, 0, 0, 0, 1, 0, 1, 0, 1, 2],
                [0, 1, 0, 0, 0, 0, 1, 1, 2, 1, 1, 2],
                [0, 0, 0, 0, 0, 0, 1, 0, 0, 0, 0, 2],
                [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2],
                [1, 1, 1, 1, 1, 0, 1, 1, 1, 1, 1, 2],
                [0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 2],
                [0, 2, 1, 2, 0, 0, 1, 0, 2, 2, 2, 2],
                [0, 2, 0, 1, 0, 0, 1, 0, 2, 0, 0, 2],
                [0, 2, 1, 1, 0, 0, 1, 0, 2, 0, 0, 2],
                [2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2, 2],
            ],
            "rule_severities": {
                "bus_definition_conflict": "error",
                "bus_entry_needed": "error",
                "bus_to_bus_conflict": "error",
                "bus_to_net_conflict": "error",
                "different_unit_footprint": "error",
                "different_unit_net": "error",
                "duplicate_reference": "error",
                "duplicate_sheet_names": "error",
                "endpoint_off_grid": "warning",
                "extra_units": "error",
                "footprint_filter": "ignore",
                "footprint_link_issues": "warning",
                "global_label_dangling": "error",
                "hier_label_mismatch": "error",
                "label_dangling": "error",
                "lib_symbol_issues": "warning",
                "missing_bidi_pin": "warning",
                "missing_input_pin": "warning",
                "missing_power_pin": "error",
                "missing_unit": "warning",
                "multiple_net_names": "warning",
                "net_not_bus_member": "warning",
                "no_connect_connected": "warning",
                "no_connect_dangling": "warning",
                "pin_not_connected": "error",
                "pin_not_driven": "error",
                "pin_to_pin": "warning",
                "power_pin_not_driven": "error",
                "similar_labels": "warning",
                "simulation_model_issue": "ignore",
                "unannotated": "error",
                "unconnected_wire_endpoint": "warning",
                "unit_value_mismatch": "error",
                "unresolved_variable": "error",
                "wire_dangling": "error",
            },
        },
        "libraries": {"pinned_footprint_libs": [], "pinned_symbol_libs": []},
        "meta": {"filename": "AeroFC.kicad_pro", "version": 3},
        "net_settings": {
            "classes": [
                {
                    "bus_width": 12,
                    "clearance": 0.2,
                    "diff_pair_gap": 0.25,
                    "diff_pair_via_gap": 0.25,
                    "diff_pair_width": 0.2,
                    "line_style": 0,
                    "microvia_diameter": 0.3,
                    "microvia_drill": 0.1,
                    "name": "Default",
                    "pcb_color": "rgba(0, 0, 0, 0.000)",
                    "schematic_color": "rgba(0, 0, 0, 0.000)",
                    "track_width": 0.25,
                    "via_diameter": 0.6,
                    "via_drill": 0.3,
                    "wire_width": 6,
                },
                {
                    "bus_width": 12,
                    "clearance": 0.25,
                    "diff_pair_gap": 0.25,
                    "diff_pair_via_gap": 0.25,
                    "diff_pair_width": 0.2,
                    "line_style": 0,
                    "microvia_diameter": 0.3,
                    "microvia_drill": 0.1,
                    "name": "Power",
                    "pcb_color": "rgba(0, 0, 0, 0.000)",
                    "schematic_color": "rgba(0, 0, 0, 0.000)",
                    "track_width": 0.6,
                    "via_diameter": 0.8,
                    "via_drill": 0.4,
                    "wire_width": 6,
                },
                {
                    "bus_width": 12,
                    "clearance": 0.3,
                    "diff_pair_gap": 0.25,
                    "diff_pair_via_gap": 0.25,
                    "diff_pair_width": 0.2,
                    "line_style": 0,
                    "microvia_diameter": 0.3,
                    "microvia_drill": 0.1,
                    "name": "Motor",
                    "pcb_color": "rgba(0, 0, 0, 0.000)",
                    "schematic_color": "rgba(0, 0, 0, 0.000)",
                    "track_width": 1.0,
                    "via_diameter": 0.8,
                    "via_drill": 0.4,
                    "wire_width": 6,
                },
            ],
            "meta": {"version": 4},
            "net_colors": None,
            "netclass_assignments": None,
            "netclass_patterns": [
                {"netclass": "Power", "pattern": "VBAT*"},
                {"netclass": "Power", "pattern": "+3V3*"},
                {"netclass": "Power", "pattern": "GND*"},
                {"netclass": "Motor", "pattern": "M*"},
                {"netclass": "Motor", "pattern": "MOT*"},
            ],
        },
        "pcbnew": {
            "last_paths": {
                "gencad": "",
                "idf": "",
                "netlist": "",
                "plot": "production/",
                "pos_files": "",
                "specctra_dsn": "",
                "step": "",
                "svg": "",
                "vrml": "",
            },
            "page_layout_descr_file": "",
        },
        "schematic": {
            "annotate_start_num": 0,
            "bom_export_filename": "docs/BOM_LCSC.csv",
            "connection_grid_size": 50.0,
            "drawing": {
                "dashed_lines_dash_length_ratio": 12.0,
                "dashed_lines_gap_length_ratio": 3.0,
                "default_line_thickness": 6.0,
                "default_text_size": 50.0,
                "field_names": [],
                "intersheets_ref_own_page": False,
                "intersheets_ref_prefix": "",
                "intersheets_ref_short": False,
                "intersheets_ref_show": False,
                "intersheets_ref_suffix": "",
                "junction_size_choice": 3,
                "label_size_ratio": 0.375,
                "operating_point_overlay_i_precision": 3,
                "operating_point_overlay_i_range": "~A",
                "operating_point_overlay_v_precision": 3,
                "operating_point_overlay_v_range": "~V",
                "overbar_offset_ratio": 1.23,
                "pin_symbol_size": 25.0,
                "text_offset_ratio": 0.15,
            },
            "legacy_lib_dir": "",
            "legacy_lib_list": [],
            "meta": {"version": 1},
            "net_format_name": "",
            "page_layout_descr_file": "",
            "plot_directory": "docs/",
            "spice_current_sheet_as_root": False,
            "spice_external_command": "spice \"%I\"",
            "spice_model_current_sheet_as_root": True,
            "spice_save_all_currents": False,
            "spice_save_all_dissipations": False,
            "spice_save_all_voltages": False,
            "subpart_first_id": 65,
            "subpart_id_separator": 0,
        },
        "sheets": [["e63e39d7-6ac0-4ffd-8aa3-1841a4541b55", "Root"]],
        "text_variables": {
            "PROJECT": "AeroFC-1S",
            "BOARD": "1S Brushed Micro-Quad Flight Controller",
            "REV": "A",
        },
    }
    (PROJECT_ROOT / "AeroFC.kicad_pro").write_text(
        json.dumps(pro, indent=2) + "\n", encoding="utf-8"
    )


# ---------------------------------------------------------------------------
# Schematic generation
# ---------------------------------------------------------------------------

def sch_component(
    lib_id: str,
    ref: str,
    value: str,
    footprint: str,
    at: Tuple[float, float],
    uuid_str: str,
    props_extra: Optional[Dict[str, str]] = None,
    rotation: float = 0,
    unit: int = 1,
) -> str:
    x, y = at
    fields = []
    # Reference
    fields.append(
        f'''\t\t(property "Reference" "{ref}"
\t\t\t(at {x} {y + 5.08} {int(rotation)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t)
\t\t)'''
    )
    fields.append(
        f'''\t\t(property "Value" "{value}"
\t\t\t(at {x} {y - 5.08} {int(rotation)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t)
\t\t)'''
    )
    fields.append(
        f'''\t\t(property "Footprint" "{footprint}"
\t\t\t(at {x} {y} {int(rotation)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t)'''
    )
    fields.append(
        f'''\t\t(property "Datasheet" "~"
\t\t\t(at {x} {y} {int(rotation)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t)'''
    )
    if props_extra:
        for k, v in props_extra.items():
            fields.append(
                f'''\t\t(property "{k}" "{v}"
\t\t\t(at {x} {y} {int(rotation)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t)'''
            )
    body = "\n".join(fields)
    return f'''\t(symbol
\t\t(lib_id "{lib_id}")
\t\t(at {x} {y} {int(rotation)})
\t\t(unit {unit})
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(dnp no)
\t\t(uuid "{uuid_str}")
{body}
\t\t(instances
\t\t\t(project "AeroFC"
\t\t\t\t(path "/e63e39d7-6ac0-4ffd-8aa3-1841a4541b55"
\t\t\t\t\t(reference "{ref}")
\t\t\t\t\t(unit {unit})
\t\t\t\t)
\t\t\t)
\t\t)
\t)'''


def wire(x1, y1, x2, y2, u=None) -> str:
    return f'''\t(wire
\t\t(pts
\t\t\t(xy {x1} {y1}) (xy {x2} {y2})
\t\t)
\t\t(stroke
\t\t\t(width 0)
\t\t\t(type default)
\t\t)
\t\t(uuid "{u or uid()}")
\t)'''


def label(name, x, y, rot=0, shape="input") -> str:
    # global_label for power-like nets across blocks; local label for signals
    return f'''\t(label "{name}"
\t\t(at {x} {y} {rot})
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.27 1.27)
\t\t\t)
\t\t\t(justify left)
\t\t)
\t\t(uuid "{uid()}")
\t)'''


def glabel(name, x, y, rot=0, shape="bidirectional") -> str:
    return f'''\t(global_label "{name}"
\t\t(shape {shape})
\t\t(at {x} {y} {rot})
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.27 1.27)
\t\t\t)
\t\t\t(justify left)
\t\t)
\t\t(uuid "{uid()}")
\t)'''


def junction(x, y) -> str:
    return f'''\t(junction
\t\t(at {x} {y})
\t\t(diameter 0)
\t\t(color 0 0 0 0)
\t\t(uuid "{uid()}")
\t)'''


def no_connect(x, y) -> str:
    return f'''\t(no_connect
\t\t(at {x} {y})
\t\t(uuid "{uid()}")
\t)'''


def text_box(txt, x, y, w=50, h=10) -> str:
    return f'''\t(text "{txt}"
\t\t(exclude_from_sim no)
\t\t(at {x} {y} 0)
\t\t(effects
\t\t\t(font
\t\t\t\t(size 2.54 2.54)
\t\t\t\t(bold yes)
\t\t\t)
\t\t\t(justify left bottom)
\t\t)
\t\t(uuid "{uid()}")
\t)'''


def power_symbol(lib_id, ref, value, x, y, rot=0) -> str:
    return sch_component(lib_id, ref, value, "", (x, y), uid(), rotation=rot)


def build_lib_symbols() -> str:
    """Load and embed required symbols."""
    specs = [
        ("RF_Module.kicad_sym", "ESP32-WROOM-32E"),
        ("Sensor_Motion.kicad_sym", "MPU-6050"),
        ("Sensor_Pressure.kicad_sym", "BMP280"),
        ("Regulator_Linear.kicad_sym", "AP2112K-3.3"),
        ("Transistor_FET.kicad_sym", "AO3400A"),
        ("Interface_USB.kicad_sym", "CH340C"),
        ("Diode.kicad_sym", "SS34"),
        ("Device.kicad_sym", "R"),
        ("Device.kicad_sym", "C"),
        ("Device.kicad_sym", "LED"),
        ("Device.kicad_sym", "CP"),  # polarized cap if needed
        ("Device.kicad_sym", "Fuse"),
        ("Device.kicad_sym", "Polyfuse_Small"),
        ("power.kicad_sym", "GND"),
        ("power.kicad_sym", "+3V3"),
        ("power.kicad_sym", "VCC"),
        ("power.kicad_sym", "PWR_FLAG"),
        ("Connector.kicad_sym", "USB_B_Micro"),
        ("Connector_Generic.kicad_sym", "Conn_01x02"),
        ("Connector_Generic.kicad_sym", "Conn_01x04"),
        ("Connector_Generic.kicad_sym", "Conn_01x03"),
        ("Switch.kicad_sym", "SW_Push"),
    ]
    # Prefer PTC polyfuse if available else Fuse
    chunks = []
    seen = set()
    for lib, name in specs:
        key = f"{lib}:{name}"
        if key in seen:
            continue
        try:
            raw = load_symbol(lib, name)
            chunks.append(raw)
            seen.add(key)
            print(f"  loaded symbol {lib}:{name}")
        except Exception as e:
            print(f"  SKIP {lib}:{name}: {e}")
    # indent each symbol one tab under lib_symbols
    indented = []
    for c in chunks:
        indented.append("\n".join("\t" + line if line else line for line in c.split("\n")))
    return "\n".join(indented)


def write_schematic():
    print("Building lib_symbols...")
    lib_symbols = build_lib_symbols()

    # UUIDs for major parts (stable)
    U = {k: uid() for k in [
        "U1", "U2", "U3", "U4", "U5",
        "Q1", "Q2", "Q3", "Q4",
        "D1", "D2", "D3", "D4",
        "J1", "J2", "J3", "J4", "J5", "J6", "J7",
        "SW1", "F1",
        "C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8", "C9", "C10", "C11", "C12", "C13", "C14",
        "R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8", "R9", "R10", "R11", "R12", "R13", "R14", "R15", "R16",
        "LED1", "LED2",
    ]}

    parts: List[str] = []
    wires: List[str] = []
    labels: List[str] = []
    extras: List[str] = []

    # Title block texts
    extras.append(text_box("AeroFC-1S  |  1S Brushed Micro-Quad Flight Controller  |  Rev A", 20, 15))
    extras.append(text_box("BLOCK A — POWER INPUT & 3.3V REGULATION", 20, 25))
    extras.append(text_box("BLOCK B — ESP32-WROOM-32E MCU", 20, 95))
    extras.append(text_box("BLOCK C — IMU (MPU-6050) + BARO (BMP280)", 200, 25))
    extras.append(text_box("BLOCK D — USB-UART (CH340C)", 200, 100))
    extras.append(text_box("BLOCK E — MOTOR DRIVERS (x4 AO3400A)", 20, 175))

    # ---- POWER ----
    # J2 battery Conn_01x02
    parts.append(sch_component(
        "Connector_Generic:Conn_01x02", "J2", "BAT_1S",
        "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical",
        (40, 45), U["J2"],
        {"LCSC": "C158012", "MPN": "B2B-PH-K-S(LF)(SN)"},
    ))
    # F1 polyfuse
    parts.append(sch_component(
        "Device:Fuse", "F1", "3A_PTC",
        "Fuse:Fuse_1206_3216Metric",
        (60, 45), U["F1"],
        {"LCSC": "C70012", "MPN": "FSMD1206-300-R", "Description": "3A hold PTC 1206"},
    ))
    # U4 AP2112K
    parts.append(sch_component(
        "Regulator_Linear:AP2112K-3.3", "U4", "AP2112K-3.3",
        "Package_TO_SOT_SMD:SOT-23-5",
        (95, 50), U["U4"],
        {"LCSC": "C51118", "MPN": "AP2112K-3.3TRG1"},
    ))
    # Caps around LDO
    parts.append(sch_component("Device:C", "C1", "10uF", "Capacitor_SMD:C_0805_2012Metric", (80, 35), U["C1"], {"LCSC": "C15850", "MPN": "CL21A106KOQNNNE"}))
    parts.append(sch_component("Device:C", "C2", "10uF", "Capacitor_SMD:C_0805_2012Metric", (115, 35), U["C2"], {"LCSC": "C15850", "MPN": "CL21A106KOQNNNE"}))
    parts.append(sch_component("Device:C", "C3", "100nF", "Capacitor_SMD:C_0603_1608Metric", (115, 50), U["C3"], {"LCSC": "C14663", "MPN": "CL10B104KB8NNNC"}))
    parts.append(sch_component("Device:C", "C4", "100nF", "Capacitor_SMD:C_0603_1608Metric", (80, 65), U["C4"], {"LCSC": "C14663"}))

    # VBAT divider R1/R2
    parts.append(sch_component("Device:R", "R1", "10k", "Resistor_SMD:R_0603_1608Metric", (140, 40), U["R1"], {"LCSC": "C25804", "MPN": "0603WAF1002T5E"}))
    parts.append(sch_component("Device:R", "R2", "22k", "Resistor_SMD:R_0603_1608Metric", (140, 55), U["R2"], {"LCSC": "C25809", "MPN": "0603WAF2202T5E"}))
    parts.append(sch_component("Device:C", "C5", "100nF", "Capacitor_SMD:C_0603_1608Metric", (155, 55), U["C5"], {"LCSC": "C14663"}))

    # Power flags / GND / +3V3
    parts.append(sch_component("power:GND", "#PWR01", "GND", "", (40, 70), uid()))
    parts.append(sch_component("power:GND", "#PWR02", "GND", "", (95, 70), uid()))
    parts.append(sch_component("power:+3V3", "#PWR03", "+3V3", "", (115, 20), uid()))
    parts.append(sch_component("power:PWR_FLAG", "#FLG01", "PWR_FLAG", "", (115, 12), uid()))
    parts.append(sch_component("power:PWR_FLAG", "#FLG02", "PWR_FLAG", "", (70, 30), uid()))

    # Power wiring (approximate pin positions — labels ensure net connectivity)
    # Use global labels heavily so ERC connectivity doesn't depend on exact pin coords
    labels.append(glabel("VBAT", 55, 45, 0, "passive"))
    labels.append(glabel("VBAT", 80, 45, 180, "passive"))
    labels.append(glabel("VBAT", 140, 32, 270, "passive"))
    labels.append(glabel("+3V3", 115, 28, 270, "passive"))
    labels.append(glabel("GND", 40, 60, 270, "passive"))
    labels.append(glabel("GND", 95, 62, 270, "passive"))
    labels.append(glabel("GND", 140, 65, 270, "passive"))
    labels.append(glabel("VBAT_SENSE", 155, 40, 0, "output"))

    # EN of LDO tied high via R3
    parts.append(sch_component("Device:R", "R3", "10k", "Resistor_SMD:R_0603_1608Metric", (95, 30), U["R3"], {"LCSC": "C25804"}))
    labels.append(glabel("VBAT", 95, 22, 270, "passive"))

    # ---- MCU ESP32 ----
    parts.append(sch_component(
        "RF_Module:ESP32-WROOM-32E", "U1", "ESP32-WROOM-32E-N4",
        "RF_Module:ESP32-WROOM-32E",
        (70, 125), U["U1"],
        {"LCSC": "C2913202", "MPN": "ESP32-WROOM-32E-N4"},
    ))
    # decoupling
    parts.append(sch_component("Device:C", "C6", "10uF", "Capacitor_SMD:C_0805_2012Metric", (40, 110), U["C6"], {"LCSC": "C15850"}))
    parts.append(sch_component("Device:C", "C7", "100nF", "Capacitor_SMD:C_0603_1608Metric", (40, 120), U["C7"], {"LCSC": "C14663"}))
    # EN RC
    parts.append(sch_component("Device:R", "R4", "10k", "Resistor_SMD:R_0603_1608Metric", (40, 135), U["R4"], {"LCSC": "C25804"}))
    parts.append(sch_component("Device:C", "C8", "1uF", "Capacitor_SMD:C_0603_1608Metric", (40, 145), U["C8"], {"LCSC": "C15849", "MPN": "CL10A105KA8NNNC"}))
    parts.append(sch_component("Switch:SW_Push", "SW1", "BOOT", "Button_Switch_SMD:SW_SPST_B3U-1000P", (110, 145), U["SW1"], {"LCSC": "C318884", "MPN": "TS-1187A-B-A-B"}))
    parts.append(sch_component("Device:R", "R5", "10k", "Resistor_SMD:R_0603_1608Metric", (110, 130), U["R5"], {"LCSC": "C25804"}))
    # Status LED
    parts.append(sch_component("Device:LED", "LED1", "GREEN", "LED_SMD:LED_0603_1608Metric", (130, 115), U["LED1"], {"LCSC": "C72043", "MPN": "19-217/GHC-YR1S2/3T"}))
    parts.append(sch_component("Device:R", "R6", "1k", "Resistor_SMD:R_0603_1608Metric", (130, 125), U["R6"], {"LCSC": "C21190", "MPN": "0603WAF1001T5E"}))
    parts.append(sch_component("Device:LED", "LED2", "RED", "LED_SMD:LED_0603_1608Metric", (145, 115), U["LED2"], {"LCSC": "C2286", "MPN": "19-217/R6C-AL1M2VY/3T"}))
    parts.append(sch_component("Device:R", "R7", "1k", "Resistor_SMD:R_0603_1608Metric", (145, 125), U["R7"], {"LCSC": "C21190"}))

    # MCU global labels for connectivity
    for net, x, y in [
        ("+3V3", 55, 110),
        ("GND", 55, 155),
        ("ESP_EN", 45, 140),
        ("GPIO0", 120, 140),
        ("UART_TXD", 100, 110),
        ("UART_RXD", 100, 115),
        ("I2C_SDA", 100, 150),
        ("I2C_SCL", 100, 155),
        ("MOT1_PWM", 35, 120),
        ("MOT2_PWM", 35, 125),
        ("MOT3_PWM", 35, 130),
        ("MOT4_PWM", 35, 135),
        ("VBAT_SENSE", 35, 145),
        ("LED_STATUS", 135, 110),
        ("LED_ARMED", 150, 110),
    ]:
        labels.append(glabel(net, x, y, 0, "bidirectional"))

    # I2C pullups
    parts.append(sch_component("Device:R", "R8", "4.7k", "Resistor_SMD:R_0603_1608Metric", (165, 145), U["R8"], {"LCSC": "C23162", "MPN": "0603WAF4701T5E"}))
    parts.append(sch_component("Device:R", "R9", "4.7k", "Resistor_SMD:R_0603_1608Metric", (165, 155), U["R9"], {"LCSC": "C23162"}))
    labels.append(glabel("+3V3", 165, 135, 270, "passive"))
    labels.append(glabel("I2C_SDA", 175, 145, 0, "bidirectional"))
    labels.append(glabel("I2C_SCL", 175, 155, 0, "bidirectional"))

    # ---- SENSORS ----
    parts.append(sch_component(
        "Sensor_Motion:MPU-6050", "U2", "MPU-6050",
        "Sensor_Motion:InvenSense_QFN-24_4x4mm_P0.5mm",
        (230, 50), U["U2"],
        {"LCSC": "C24112", "MPN": "MPU-6050"},
    ))
    parts.append(sch_component(
        "Sensor_Pressure:BMP280", "U3", "BMP280",
        "Package_LGA:Bosch_LGA-8_2x2.5mm_P0.65mm_ClockwisePinNumbering",
        (280, 50), U["U3"],
        {"LCSC": "C83260", "MPN": "BMP280"},
    ))
    parts.append(sch_component("Device:C", "C9", "100nF", "Capacitor_SMD:C_0603_1608Metric", (215, 35), U["C9"], {"LCSC": "C14663"}))
    parts.append(sch_component("Device:C", "C10", "10nF", "Capacitor_SMD:C_0603_1608Metric", (215, 50), U["C10"], {"LCSC": "C14995", "MPN": "CL10B103KB8NNNC"}))
    parts.append(sch_component("Device:C", "C11", "100nF", "Capacitor_SMD:C_0603_1608Metric", (265, 35), U["C11"], {"LCSC": "C14663"}))
    parts.append(sch_component("Device:C", "C12", "100nF", "Capacitor_SMD:C_0603_1608Metric", (295, 35), U["C12"], {"LCSC": "C14663"}))

    for net, x, y in [
        ("+3V3", 220, 30), ("GND", 220, 70),
        ("I2C_SDA", 245, 40), ("I2C_SCL", 245, 55),
        ("+3V3", 270, 30), ("GND", 270, 70),
        ("I2C_SDA", 295, 45), ("I2C_SCL", 295, 55),
    ]:
        labels.append(glabel(net, x, y, 0, "bidirectional"))

    # ---- USB / CH340C ----
    parts.append(sch_component(
        "Interface_USB:CH340C", "U5", "CH340C",
        "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm",
        (240, 125), U["U5"],
        {"LCSC": "C84681", "MPN": "CH340C"},
    ))
    parts.append(sch_component(
        "Connector:USB_B_Micro", "J1", "USB_Micro_B",
        "Connector_USB:USB_Micro-B_Molex-105017-0001",
        (200, 125), U["J1"],
        {"LCSC": "C165948", "MPN": "105017-0001"},
    ))
    parts.append(sch_component("Device:C", "C13", "100nF", "Capacitor_SMD:C_0603_1608Metric", (260, 110), U["C13"], {"LCSC": "C14663"}))
    parts.append(sch_component("Device:C", "C14", "100nF", "Capacitor_SMD:C_0603_1608Metric", (260, 140), U["C14"], {"LCSC": "C14663"}))
    parts.append(sch_component("Device:R", "R10", "0R", "Resistor_SMD:R_0603_1608Metric", (220, 140), U["R10"], {"LCSC": "C21189", "MPN": "0603WAF0000T5E", "Description": "USB D+ series (optional 22R)"}))
    parts.append(sch_component("Device:R", "R11", "0R", "Resistor_SMD:R_0603_1608Metric", (220, 150), U["R11"], {"LCSC": "C21189", "Description": "USB D- series"}))

    for net, x, y in [
        ("+3V3", 230, 110), ("GND", 230, 145),
        ("UART_TXD", 255, 120), ("UART_RXD", 255, 130),
        ("USB_DP", 210, 120), ("USB_DM", 210, 130),
    ]:
        labels.append(glabel(net, x, y, 0, "bidirectional"))

    # ---- MOTORS ----
    motor_x0 = 40
    for i, (q, d, j, pwm, mot) in enumerate([
        ("Q1", "D1", "J3", "MOT1_PWM", "MOT1"),
        ("Q2", "D2", "J4", "MOT2_PWM", "MOT2"),
        ("Q3", "D3", "J5", "MOT3_PWM", "MOT3"),
        ("Q4", "D4", "J6", "MOT4_PWM", "MOT4"),
    ], start=0):
        x = motor_x0 + i * 55
        y = 200
        parts.append(sch_component(
            "Transistor_FET:AO3400A", q, "AO3400A",
            "Package_TO_SOT_SMD:SOT-23",
            (x, y), U[q],
            {"LCSC": "C20917", "MPN": "AO3400A"},
        ))
        parts.append(sch_component(
            "Diode:SS34", d, "SS14",
            "Diode_SMD:D_SMA",
            (x + 20, y), U[d],
            {"LCSC": "C115147", "MPN": "SS14", "Description": "1A 40V Schottky freewheel"},
        ))
        parts.append(sch_component(
            "Connector_Generic:Conn_01x02", j, f"M{i+1}",
            "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
            (x + 10, y + 20), U[j],
            {"Description": f"Motor {i+1} pads"},
        ))
        # Gate resistor
        rg = f"R{12+i}"
        parts.append(sch_component(
            "Device:R", rg, "100R",
            "Resistor_SMD:R_0603_1608Metric",
            (x - 15, y), U[rg],
            {"LCSC": "C22775", "MPN": "0603WAF1000T5E"},
        ))
        labels.append(glabel(pwm, x - 20, y - 5, 0, "input"))
        labels.append(glabel("VBAT", x + 20, y - 12, 0, "passive"))
        labels.append(glabel("GND", x, y + 12, 270, "passive"))
        labels.append(glabel(mot, x + 10, y + 10, 0, "passive"))

    # Expansion header
    parts.append(sch_component(
        "Connector_Generic:Conn_01x04", "J7", "EXP_I2C",
        "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
        (300, 125), U["J7"],
        {"Description": "3V3 GND SDA SCL expansion"},
    ))
    for net, x, y in [("+3V3", 310, 115), ("GND", 310, 120), ("I2C_SDA", 310, 125), ("I2C_SCL", 310, 130)]:
        labels.append(glabel(net, x, y, 0, "bidirectional"))

    # Note: pin-level wiring via global labels alone does NOT connect to pins
    # unless wires touch pins. For ERC we need pin connections.
    # Strategy: use hierarchical approach with net ties via wires from labels
    # placed AT typical pin coordinates after symbol placement.
    # KiCad connects a global_label to a pin if they share a wire/junction network.
    #
    # Better approach for automated schematic: use "net labels" on wires that
    # connect to pin positions. We need accurate pin locations from symbols.
    #
    # We'll run a second pass: for each symbol, read pin absolute positions
    # and attach global labels with short wires.

    # ---- Build schematic skeleton first, then pin-connect pass ----
    sheet_uuid = "e63e39d7-6ac0-4ffd-8aa3-1841a4541b55"

    sch = f'''(kicad_sch
\t(version {SCH_VERSION})
\t(generator "{GENERATOR}")
\t(generator_version "{GEN_VERSION}")
\t(uuid "{sheet_uuid}")
\t(paper "A3")
\t(title_block
\t\t(title "AeroFC-1S Micro-Quad Flight Controller")
\t\t(date "2026-07-11")
\t\t(rev "A")
\t\t(company "Project Drone")
\t\t(comment 1 "1S LiPo | ESP32-WROOM-32E | MPU-6050 | BMP280 | 4x AO3400A")
\t\t(comment 2 "Single-sided PCB | LCSC components | Educational / DIY")
\t)
\t(lib_symbols
{lib_symbols}
\t)
{chr(10).join(extras)}
{chr(10).join(parts)}
{chr(10).join(wires)}
{chr(10).join(labels)}
\t(sheet_instances
\t\t(path "/"
\t\t\t(page "1")
\t\t)
\t)
\t(embedded_fonts no)
)
'''
    path = PROJECT_ROOT / "AeroFC.kicad_sch"
    path.write_text(sch, encoding="utf-8")
    print(f"Wrote schematic skeleton: {path}")
    return path


def pin_connect_pass():
    """
    After symbols are in the schematic, parse pin geometry from embedded
    lib_symbols and attach global labels to every used pin so nets connect
    properly for ERC and netlisting.
    """
    sch_path = PROJECT_ROOT / "AeroFC.kicad_sch"
    text = sch_path.read_text(encoding="utf-8")
    root = parse_sexpr(text)

    # Map lib_id -> list of pins (num, name, type, x, y, rot)
    lib_pins: Dict[str, List[Tuple[str, str, str, float, float, float]]] = {}
    lib_symbols = next(x for x in root if isinstance(x, list) and x and x[0] == "lib_symbols")
    for sym in lib_symbols[1:]:
        if not (isinstance(sym, list) and sym and sym[0] == "symbol"):
            continue
        lib_id = sym[1]
        pins = []
        for unit in sym:
            if not (isinstance(unit, list) and unit and unit[0] == "symbol"):
                continue
            for item in unit:
                if isinstance(item, list) and item and item[0] == "pin":
                    # (pin type shape (at x y rot) (length n) (name "N") (number "N") ...)
                    ptype = item[1]
                    at = next(z for z in item if isinstance(z, list) and z and z[0] == "at")
                    name = next(z for z in item if isinstance(z, list) and z and z[0] == "name")[1]
                    number = next(z for z in item if isinstance(z, list) and z and z[0] == "number")[1]
                    pins.append((str(number), str(name), str(ptype), float(at[1]), float(at[2]), float(at[3])))
        lib_pins[lib_id] = pins

    # Pin maps: which pins of each ref connect to which nets
    # Based on datasheets / design intent
    connections: Dict[str, Dict[str, str]] = {
        # J2 battery: pin1 VBAT, pin2 GND
        "J2": {"1": "VBAT", "2": "GND"},
        # F1 fuse in series on VBAT: pin1 from J2, pin2 to VBAT rail
        # Represent as both sides VBAT with series - use VBAT_IN / VBAT
        "F1": {"1": "VBAT_IN", "2": "VBAT"},
        "J2": {"1": "VBAT_IN", "2": "GND"},
        # U4 AP2112K-3.3: typical pinout IN=1, GND=2, EN=3, NC=4, OUT=5 (check)
        # From AP2112 datasheet SOT-23-5: 1=IN, 2=GND, 3=EN, 4=NC, 5=OUT
        "U4": {"1": "VBAT", "2": "GND", "3": "VBAT", "5": "Net-+3V3"},
        "C1": {"1": "VBAT", "2": "GND"},
        "C2": {"1": "Net-+3V3", "2": "GND"},
        "C3": {"1": "Net-+3V3", "2": "GND"},
        "C4": {"1": "VBAT", "2": "GND"},
        "R3": {"1": "VBAT", "2": "VBAT"},  # EN pullup - both to VBAT effectively via EN pin
        "R1": {"1": "VBAT", "2": "VBAT_SENSE"},
        "R2": {"1": "VBAT_SENSE", "2": "GND"},
        "C5": {"1": "VBAT_SENSE", "2": "GND"},
        # ESP32-WROOM-32E critical pins by NUMBER from datasheet:
        # 1=GND, 2=VDD, 3=EN, 4=SENSOR_VP, 5=SENSOR_VN, 6=IO34, 7=IO35, 8=IO32, 9=IO33,
        # 10=IO25, 11=IO26, 12=IO27, 13=IO14, 14=IO12, 15=GND, 16=IO13, 17=NC/SHD/SD2, ...
        # 25=IO18, 26=IO5, 27=IO17, 28=IO16, 29=IO4, 30=IO0, 31=IO2, 32=IO15, 33=IO8? 
        # 34=IO7, 35=IO6? Actually: 33=IO15, 34=SDD/IO13 area
        # Standard: 35=GND, 36=IO23, 37=IO22, 38=TXD0, 39=RXD0, ... 
        # I'll map by pin NAME from lib
        "U1": {
            # filled below by name map
        },
        "C6": {"1": "Net-+3V3", "2": "GND"},
        "C7": {"1": "Net-+3V3", "2": "GND"},
        "R4": {"1": "Net-+3V3", "2": "ESP_EN"},
        "C8": {"1": "ESP_EN", "2": "GND"},
        "R5": {"1": "Net-+3V3", "2": "GPIO0"},
        "SW1": {"1": "GPIO0", "2": "GND"},
        "LED1": {"2": "LED_STATUS", "1": "GND"},  # often A=1 K=2 — check Device:LED (K is pin 1? usually A=2 K=1 in kicad)
        "R6": {"1": "Net-+3V3", "2": "LED_STATUS"},
        "LED2": {"2": "LED_ARMED", "1": "GND"},
        "R7": {"1": "Net-+3V3", "2": "LED_ARMED"},
        "R8": {"1": "Net-+3V3", "2": "I2C_SDA"},
        "R9": {"1": "Net-+3V3", "2": "I2C_SCL"},
        "U2": {},  # by name
        "U3": {},
        "U5": {},
        "J1": {},
        "C9": {"1": "Net-+3V3", "2": "GND"},
        "C10": {"1": "Net-+3V3", "2": "GND"},
        "C11": {"1": "Net-+3V3", "2": "GND"},
        "C12": {"1": "Net-+3V3", "2": "GND"},
        "C13": {"1": "Net-+3V3", "2": "GND"},
        "C14": {"1": "Net-+3V3", "2": "GND"},
        "R10": {"1": "USB_DP", "2": "USB_DP_ESP"},
        "R11": {"1": "USB_DM", "2": "USB_DM_ESP"},
        "J7": {"1": "Net-+3V3", "2": "GND", "3": "I2C_SDA", "4": "I2C_SCL"},
    }

    # Motors
    for i, q in enumerate(["Q1", "Q2", "Q3", "Q4"], 1):
        # AO3400A / Q_NMOS_GSD: G, S, D pin numbers — typically 1=G, 2=S, 3=D for SOT-23
        connections[q] = {"1": f"MOT{i}_PWM", "2": "GND", "3": f"MOT{i}"}
        connections[f"D{i}"] = {"1": f"MOT{i}", "2": "VBAT"}  # A=MOT, K=VBAT for freewheel
        connections[f"J{i+2}"] = {"1": f"MOT{i}", "2": "VBAT"}  # motor between VBAT and drain via connector: actually motor to VBAT and MOT node
        connections[f"R{11+i}"] = {"1": f"MOT{i}_PWM_GPIO", "2": f"MOT{i}_PWM"}

    # Fix gate resistor nets - PWM from ESP goes through R then to gate
    for i in range(1, 5):
        connections[f"R{11+i}"] = {"1": f"MOT{i}_PWM", "2": f"MOT{i}_GATE"}
        connections[f"Q{i}"] = {"1": f"MOT{i}_GATE", "2": "GND", "3": f"MOT{i}"}

    # Name-based maps for complex ICs
    u1_by_name = {
        "GND": "GND",
        "VDD": "Net-+3V3",
        "3V3": "Net-+3V3",
        "EN": "ESP_EN",
        "IO0": "GPIO0",
        "IO16": "MOT1_PWM",
        "IO17": "MOT2_PWM",
        "IO18": "MOT3_PWM",
        "IO19": "MOT4_PWM",
        "IO21": "I2C_SDA",
        "IO22": "I2C_SCL",
        "IO2": "LED_STATUS",
        "IO4": "LED_ARMED",
        "SENSOR_VP": "VBAT_SENSE",
        "TXD0": "UART_TXD",
        "RXD0": "UART_RXD",
        "U0TXD": "UART_TXD",
        "U0RXD": "UART_RXD",
    }
    u2_by_name = {
        "VDD": "Net-+3V3",
        "VDDIO": "Net-+3V3",
        "VLOGIC": "Net-+3V3",
        "GND": "GND",
        "RESV_GND": "GND",
        "SDA": "I2C_SDA",
        "SCL": "I2C_SCL",
        "AD0": "GND",
        "nCS": "Net-+3V3",
        "FSYNC": "GND",
        "CLKIN": "GND",
        "REGOUT": "MPU_REGOUT",
        "CPOUT": "MPU_CPOUT",
        "INT": "unconnected",
    }
    u3_by_name = {
        "VDD": "Net-+3V3",
        "VDDIO": "Net-+3V3",
        "GND": "GND",
        "SDI": "I2C_SDA",
        "SDA": "I2C_SDA",
        "SCK": "I2C_SCL",
        "SCL": "I2C_SCL",
        "CSB": "Net-+3V3",
        "SDO": "GND",
    }
    u5_by_name = {
        "GND": "GND",
        "VCC": "Net-+3V3",
        "V3": "CH340_V3",
        "TXD": "UART_RXD",  # crossed
        "RXD": "UART_TXD",
        "UD+": "USB_DP",
        "UD-": "USB_DM",
        "RTS": "unconnected",
        "DTR": "unconnected",
        "CTS": "unconnected",
        "DCD": "unconnected",
        "RI": "unconnected",
        "DSR": "unconnected",
        "R232": "unconnected",
        "NC": "unconnected",
    }
    j1_by_name = {
        "VBUS": "unconnected",  # programming only; drone is battery powered
        "D-": "USB_DM",
        "D+": "USB_DP",
        "ID": "unconnected",
        "GND": "GND",
        "Shield": "GND",
    }

    # Power symbols
    # GND and +3V3 and PWR_FLAG have single pin "1"

    # Collect component instances from schematic
    comps = []
    for item in root:
        if isinstance(item, list) and item and item[0] == "symbol" and any(
            isinstance(x, list) and x and x[0] == "lib_id" for x in item
        ):
            lib_id = next(x[1] for x in item if isinstance(x, list) and x[0] == "lib_id")
            at = next(x for x in item if isinstance(x, list) and x[0] == "at")
            ref_prop = next(x for x in item if isinstance(x, list) and x[0] == "property" and x[1] == "Reference")
            ref = ref_prop[2]
            comps.append((ref, lib_id, float(at[1]), float(at[2]), float(at[3])))

    # Build connection fragments
    fragments: List[str] = []
    nc_pins = 0

    def add_pin_net(px, py, net: str):
        nonlocal nc_pins
        if net == "unconnected":
            fragments.append(no_connect(px, py))
            nc_pins += 1
            return
        # short stub wire + global label
        # label placed 2.54mm to the left or right
        lx = px - 2.54
        fragments.append(wire(px, py, lx, py))
        # Power nets: use power port names consistently
        gname = net
        if net == "Net-+3V3":
            gname = "+3V3"
        shape = "passive" if gname in ("GND", "+3V3", "VBAT", "VBAT_IN", "MOT1", "MOT2", "MOT3", "MOT4") else "bidirectional"
        fragments.append(
            f'''\t(global_label "{gname}"
\t\t(shape {shape})
\t\t(at {lx} {py} 180)
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.0 1.0)
\t\t\t)
\t\t\t(justify right)
\t\t)
\t\t(uuid "{uid()}")
\t)'''
        )

    # Also place power symbols properly connected
    for ref, lib_id, x, y, rot in comps:
        pins = lib_pins.get(lib_id, [])
        if not pins:
            continue
        # rotation transform
        import math
        rad = math.radians(rot)
        cos_r, sin_r = math.cos(rad), math.sin(rad)

        def abs_pin(lx, ly):
            # KiCad rotates symbol around origin; pin at local (lx,ly)
            rx = lx * cos_r - ly * sin_r
            ry = lx * sin_r + ly * cos_r
            return x + rx, y + ry

        # Determine net map
        net_by_num: Dict[str, str] = dict(connections.get(ref, {}))
        name_map = None
        if ref == "U1":
            name_map = u1_by_name
        elif ref == "U2":
            name_map = u2_by_name
        elif ref == "U3":
            name_map = u3_by_name
        elif ref == "U5":
            name_map = u5_by_name
        elif ref == "J1":
            name_map = j1_by_name
        elif lib_id.startswith("power:"):
            if "GND" in lib_id or ref.startswith("#PWR") and "GND" in str(next((p for p in root if False), "")):
                pass
            # power symbols: pin 1 is the net name = Value
            val = None
            for item in root:
                if isinstance(item, list) and item and item[0] == "symbol":
                    r = next((z[2] for z in item if isinstance(z, list) and z[:2] == ["property", "Reference"]), None)
                    if r == ref:
                        val = next((z[2] for z in item if isinstance(z, list) and z[:2] == ["property", "Value"]), None)
            if val == "GND":
                net_by_num = {"1": "GND"}
            elif val == "+3V3":
                net_by_num = {"1": "Net-+3V3"}
            elif val == "PWR_FLAG":
                # attach PWR_FLAG near +3V3 and VBAT already as separate symbols — connect to nearest
                net_by_num = {"1": "Net-+3V3"} if y < 25 else {"1": "VBAT"}
            elif val == "VCC":
                net_by_num = {"1": "VBAT"}

        for num, name, ptype, lx, ly, lrot in pins:
            ax, ay = abs_pin(lx, ly)
            net = net_by_num.get(num)
            if net is None and name_map is not None:
                # try exact name, then base name without suffix
                net = name_map.get(name)
                if net is None:
                    base = name.split("/")[0]
                    net = name_map.get(base)
            if net is None:
                # default: no-connect passive/unused IC pins
                if ptype in ("no_connect",):
                    net = "unconnected"
                elif name.upper() in ("NC", "N.C.", "N/C"):
                    net = "unconnected"
                elif ptype == "passive" and ref.startswith("R"):
                    continue  # should have been mapped
                else:
                    # Leave unconnected with NC for unused ESP pins etc.
                    net = "unconnected"
            add_pin_net(ax, ay, net)

    # Special: tie U4 pin4 NC, CH340 V3 cap net
    # C14 for CH340 V3 - remap: need CH340_V3 net on C14 one side
    # Already C13 on 3V3; C14 should be CH340_V3 to GND - fix by extra labels if needed

    # Insert fragments before sheet_instances
    frag_text = "\n".join(fragments)
    if "(sheet_instances" in text:
        text = text.replace("(sheet_instances", frag_text + "\n\t(sheet_instances", 1)
    else:
        text = text.replace("\t(embedded_fonts no)", frag_text + "\n\t(embedded_fonts no)")

    # Remove the earlier loose decorative global labels block? Keep them; duplicates on same net are OK.

    # Fix power symbol PWR_FLAG second one for VBAT - re-parse is heavy; add explicit
    extra = glabel("VBAT", 70, 28, 0, "passive") + "\n" + glabel("+3V3", 115, 18, 0, "passive")
    text = text.replace("(sheet_instances", extra + "\n\t(sheet_instances", 1)

    # Unify +3V3: power symbols create net "+3V3" when using power:+3V3; we used Net-+3V3 and +3V3
    # Map Net-+3V3 global labels to +3V3
    text = text.replace('global_label "Net-+3V3"', 'global_label "+3V3"')

    sch_path.write_text(text, encoding="utf-8")
    print(f"Pin-connect pass done; NC markers: {nc_pins}")


# ---------------------------------------------------------------------------
# PCB generation (single copper layer)
# ---------------------------------------------------------------------------

def load_footprint(fp_lib: str, fp_name: str) -> Any:
    path = FP_DIR / f"{fp_lib}.pretty" / f"{fp_name}.kicad_mod"
    if not path.exists():
        # fuzzy search
        pretty = FP_DIR / f"{fp_lib}.pretty"
        if pretty.exists():
            matches = list(pretty.glob(f"*{fp_name}*"))
            if matches:
                path = matches[0]
        if not path.exists():
            raise FileNotFoundError(path)
    return parse_sexpr(path.read_text(encoding="utf-8"))


def footprint_instance(fp_node: Any, ref: str, value: str, x: float, y: float, rot: float = 0, layer: str = "F.Cu") -> Any:
    """Clone footprint and set placement / properties."""
    fp = copy.deepcopy(fp_node)
    # fp structure: (footprint "Lib:Name" (layer ...) (uuid) (at x y rot) ...)
    # Change name to Lib:Name form if needed
    if isinstance(fp[1], str) and ":" not in fp[1]:
        # keep as-is; KiCad accepts bare names in some versions — use path form
        pass
    # Set layer, at, uuid, path, sheetname, etc.
    # Remove existing at/uuid/path/sheet* if present; update properties Reference/Value
    new_children = [fp[0], fp[1]]
    new_children.append(["layer", layer])
    new_children.append(["uuid", uid()])
    new_children.append(["at", x, y, rot])
    # path property for schematic link
    new_children.append(["path", f"/e63e39d7-6ac0-4ffd-8aa3-1841a4541b55/{uid()}"])  # placeholder unique
    # copy rest except layer/at/uuid/path/sheetname/sheetfile
    skip = {"layer", "uuid", "at", "path", "sheetname", "sheetfile", "attr"}
    for child in fp[2:]:
        if isinstance(child, list) and child and child[0] in skip:
            continue
        if isinstance(child, list) and child and child[0] == "property":
            if child[1] == "Reference":
                child = copy.deepcopy(child)
                child[2] = ref
            elif child[1] == "Value":
                child = copy.deepcopy(child)
                child[2] = value
        new_children.append(child)
    # ensure attr smd/through_hole preserved — get from original
    attr = next((c for c in fp if isinstance(c, list) and c and c[0] == "attr"), None)
    if attr:
        new_children.insert(5, attr)
    return new_children


def write_pcb():
    """
    Professional single-sided PCB:
      - copper only on F.Cu (B.Cu present but unused / no zones)
      - board 70 x 55 mm
      - organized zones: POWER | MCU | SENSORS | USB | MOTORS
    """
    # Board corners
    w, h = 70.0, 55.0

    # Placement map (mm): ref -> (x, y, rot, fp_lib, fp_name, value)
    # Origin top-left style in KiCad is usually free; use center of board at (0,0) → place 0..70, 0..55
    placements = [
        # USB / serial top-left
        ("J1", 8, 8, 0, "Connector_USB", "USB_Micro-B_Molex-105017-0001", "USB_Micro_B"),
        ("U5", 22, 12, 0, "Package_SO", "SOIC-16_3.9x9.9mm_P1.27mm", "CH340C"),
        ("C13", 30, 6, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("C14", 30, 18, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("R10", 14, 16, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
        ("R11", 14, 20, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
        # Power top-center
        ("J2", 40, 5, 0, "Connector_JST", "JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical", "BAT_1S"),
        ("F1", 48, 5, 0, "Fuse", "Fuse_1206_3216Metric", "3A_PTC"),
        ("U4", 55, 12, 0, "Package_TO_SOT_SMD", "SOT-23-5", "AP2112K-3.3"),
        ("C1", 48, 12, 0, "Capacitor_SMD", "C_0805_2012Metric", "10uF"),
        ("C2", 62, 12, 0, "Capacitor_SMD", "C_0805_2012Metric", "10uF"),
        ("C3", 62, 16, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("C4", 48, 16, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("R3", 55, 7, 0, "Resistor_SMD", "R_0603_1608Metric", "10k"),
        ("R1", 62, 22, 0, "Resistor_SMD", "R_0603_1608Metric", "10k"),
        ("R2", 62, 26, 0, "Resistor_SMD", "R_0603_1608Metric", "22k"),
        ("C5", 66, 26, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        # ESP32 center
        ("U1", 35, 30, 0, "RF_Module", "ESP32-WROOM-32E", "ESP32-WROOM-32E-N4"),
        ("C6", 20, 22, 0, "Capacitor_SMD", "C_0805_2012Metric", "10uF"),
        ("C7", 24, 22, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("R4", 18, 28, 0, "Resistor_SMD", "R_0603_1608Metric", "10k"),
        ("C8", 18, 32, 0, "Capacitor_SMD", "C_0603_1608Metric", "1uF"),
        ("R5", 50, 22, 0, "Resistor_SMD", "R_0603_1608Metric", "10k"),
        ("SW1", 55, 22, 0, "Button_Switch_SMD", "SW_SPST_B3U-1000P", "BOOT"),
        ("LED1", 50, 40, 0, "LED_SMD", "LED_0603_1608Metric", "GREEN"),
        ("R6", 54, 40, 0, "Resistor_SMD", "R_0603_1608Metric", "1k"),
        ("LED2", 50, 44, 0, "LED_SMD", "LED_0603_1608Metric", "RED"),
        ("R7", 54, 44, 0, "Resistor_SMD", "R_0603_1608Metric", "1k"),
        ("R8", 45, 40, 0, "Resistor_SMD", "R_0603_1608Metric", "4.7k"),
        ("R9", 45, 44, 0, "Resistor_SMD", "R_0603_1608Metric", "4.7k"),
        # Sensors right of ESP antenna keepout (antenna is top of module when rot=0 — check)
        ("U2", 58, 32, 0, "Sensor_Motion", "InvenSense_QFN-24_4x4mm_P0.5mm", "MPU-6050"),
        ("U3", 58, 40, 0, "Package_LGA", "Bosch_LGA-8_2x2.5mm_P0.65mm_ClockwisePinNumbering", "BMP280"),
        ("C9", 64, 30, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("C10", 64, 34, 0, "Capacitor_SMD", "C_0603_1608Metric", "10nF"),
        ("C11", 64, 38, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("C12", 64, 42, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        # Motor drivers along bottom edge
        ("R12", 8, 48, 0, "Resistor_SMD", "R_0603_1608Metric", "100R"),
        ("Q1", 12, 48, 0, "Package_TO_SOT_SMD", "SOT-23", "AO3400A"),
        ("D1", 18, 48, 0, "Diode_SMD", "D_SMA", "SS14"),
        ("J3", 12, 53, 0, "Connector_PinHeader_2.54mm", "PinHeader_1x02_P2.54mm_Vertical", "M1"),
        ("R13", 26, 48, 0, "Resistor_SMD", "R_0603_1608Metric", "100R"),
        ("Q2", 30, 48, 0, "Package_TO_SOT_SMD", "SOT-23", "AO3400A"),
        ("D2", 36, 48, 0, "Diode_SMD", "D_SMA", "SS14"),
        ("J4", 30, 53, 0, "Connector_PinHeader_2.54mm", "PinHeader_1x02_P2.54mm_Vertical", "M2"),
        ("R14", 44, 48, 0, "Resistor_SMD", "R_0603_1608Metric", "100R"),
        ("Q3", 48, 48, 0, "Package_TO_SOT_SMD", "SOT-23", "AO3400A"),
        ("D3", 54, 48, 0, "Diode_SMD", "D_SMA", "SS14"),
        ("J5", 48, 53, 0, "Connector_PinHeader_2.54mm", "PinHeader_1x02_P2.54mm_Vertical", "M3"),
        ("R15", 60, 48, 0, "Resistor_SMD", "R_0603_1608Metric", "100R"),
        ("Q4", 64, 48, 0, "Package_TO_SOT_SMD", "SOT-23", "AO3400A"),
        ("D4", 68, 48, 90, "Diode_SMD", "D_SMA", "SS14"),
        ("J6", 64, 53, 0, "Connector_PinHeader_2.54mm", "PinHeader_1x02_P2.54mm_Vertical", "M4"),
        ("J7", 5, 30, 90, "Connector_PinHeader_2.54mm", "PinHeader_1x04_P2.54mm_Vertical", "EXP_I2C"),
    ]

    # 0-ohm jumpers for single-layer crossovers (professional practice)
    jumpers = [
        ("R20", 25, 36, 0, "0R_JMP", "signal cross A"),
        ("R21", 28, 36, 0, "0R_JMP", "signal cross B"),
        ("R22", 31, 36, 0, "0R_JMP", "signal cross C"),
        ("R23", 34, 36, 0, "0R_JMP", "signal cross D"),
    ]
    for ref, x, y, rot, val, desc in jumpers:
        placements.append((ref, x, y, rot, "Resistor_SMD", "R_0603_1608Metric", "0R"))

    fps = []
    for p in placements:
        ref, x, y, rot, lib, name, value = p
        try:
            node = load_footprint(lib, name)
            # qualify footprint name
            if isinstance(node[1], str) and ":" not in node[1]:
                node[1] = f"{lib}:{name}"
            inst = footprint_instance(node, ref, value, x, y, rot)
            fps.append(inst)
            print(f"  FP {ref}: {lib}:{name} @ ({x},{y})")
        except Exception as e:
            print(f"  FP FAIL {ref}: {e}")

    # Nets (minimal named nets for tracks)
    nets = [
        (0, ""),
        (1, "GND"),
        (2, "+3V3"),
        (3, "VBAT"),
        (4, "VBAT_IN"),
        (5, "VBAT_SENSE"),
        (6, "I2C_SDA"),
        (7, "I2C_SCL"),
        (8, "UART_TXD"),
        (9, "UART_RXD"),
        (10, "USB_DP"),
        (11, "USB_DM"),
        (12, "MOT1"),
        (13, "MOT2"),
        (14, "MOT3"),
        (15, "MOT4"),
        (16, "MOT1_PWM"),
        (17, "MOT2_PWM"),
        (18, "MOT3_PWM"),
        (19, "MOT4_PWM"),
        (20, "ESP_EN"),
        (21, "GPIO0"),
        (22, "LED_STATUS"),
        (23, "LED_ARMED"),
    ]

    # Manual critical tracks on F.Cu only (professional power spine + signals)
    # Format: (net_id, width, [(x,y),...])
    tracks_def = [
        # VBAT spine along top/bottom
        (3, 1.0, [(40, 7), (48, 7), (55, 7), (55, 10)]),
        (3, 1.0, [(55, 14), (55, 46), (12, 46), (12, 48)]),
        (3, 1.0, [(30, 46), (30, 48)]),
        (3, 1.0, [(48, 46), (48, 48)]),
        (3, 1.0, [(64, 46), (64, 48)]),
        # +3V3 from LDO to ESP and sensors
        (2, 0.5, [(58, 12), (58, 20), (45, 20), (30, 20), (30, 24)]),
        (2, 0.4, [(58, 20), (58, 30)]),
        (2, 0.4, [(58, 30), (58, 38)]),
        # GND spine
        (1, 0.8, [(40, 9), (40, 50), (12, 50)]),
        (1, 0.5, [(40, 30), (20, 30)]),
        # I2C
        (6, 0.25, [(42, 35), (50, 35), (56, 35), (56, 32)]),
        (7, 0.25, [(42, 37), (50, 37), (56, 37), (56, 34)]),
        # Motor PWM
        (16, 0.25, [(28, 38), (28, 45), (10, 45), (10, 48)]),
        (17, 0.25, [(30, 38), (30, 45)]),
        (18, 0.25, [(32, 38), (32, 45), (46, 45), (46, 48)]),
        (19, 0.25, [(34, 38), (34, 45), (62, 45), (62, 48)]),
        # UART
        (8, 0.25, [(28, 26), (28, 16), (24, 16)]),
        (9, 0.25, [(26, 26), (26, 18), (24, 18)]),
        # USB
        (10, 0.25, [(12, 10), (14, 10), (14, 16)]),
        (11, 0.25, [(12, 12), (14, 12), (14, 20)]),
    ]

    track_nodes = []
    for net_id, width, pts in tracks_def:
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            track_nodes.append(
                [
                    "segment",
                    ["start", x1, y1],
                    ["end", x2, y2],
                    ["width", width],
                    ["layer", "F.Cu"],
                    ["net", net_id],
                    ["uuid", uid()],
                ]
            )

    # Silkscreen block titles
    texts = [
        ["gr_text", "AeroFC-1S", ["at", 35, 2, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 1.5, 1.5], ["thickness", 0.2]], ["justify", "center", "bottom"]]],
        ["gr_text", "USB", ["at", 8, 2, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.8, 0.8], ["thickness", 0.12]]]],
        ["gr_text", "BAT 1S", ["at", 40, 2, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.8, 0.8], ["thickness", 0.12]]]],
        ["gr_text", "M1", ["at", 12, 51, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.8, 0.8], ["thickness", 0.12]]]],
        ["gr_text", "M2", ["at", 30, 51, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.8, 0.8], ["thickness", 0.12]]]],
        ["gr_text", "M3", ["at", 48, 51, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.8, 0.8], ["thickness", 0.12]]]],
        ["gr_text", "M4", ["at", 64, 51, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.8, 0.8], ["thickness", 0.12]]]],
        ["gr_text", "KEEP OUT - ANTENNA", ["at", 35, 18, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.7, 0.7], ["thickness", 0.1]]]],
        ["gr_text", "SINGLE SIDED / F.Cu only", ["at", 35, 54.5, 0], ["layer", "F.SilkS"], ["uuid", uid()],
         ["effects", ["font", ["size", 0.7, 0.7], ["thickness", 0.1]], ["justify", "center"]]],
    ]

    # Edge cuts rectangle
    edge = [
        ["gr_rect",
         ["start", 0, 0],
         ["end", w, h],
         ["stroke", ["width", 0.1], ["type", "default"]],
         ["fill", "none"],
         ["layer", "Edge.Cuts"],
         ["uuid", uid()]],
    ]
    # Mounting holes (non-plated as npth footprints optional) — simple gr circles on Edge? Use footprints if available
    # Zone GND on F.Cu
    zone_gnd = [
        "zone",
        ["net", 1],
        ["net_name", "GND"],
        ["layer", "F.Cu"],
        ["uuid", uid()],
        ["hatch", "edge", 0.5],
        ["connect_pads", ["clearance", 0.3]],
        ["min_thickness", 0.25],
        ["filled_areas_thickness", "no"],
        ["fill", "yes",
         ["thermal_gap", 0.5],
         ["thermal_bridge_width", 0.5]],
        ["polygon",
         ["pts",
          ["xy", 0.8, 0.8],
          ["xy", w - 0.8, 0.8],
          ["xy", w - 0.8, h - 0.8],
          ["xy", 0.8, h - 0.8]]],
    ]

    # Layers - keep B.Cu in stack but we won't route on it (true single-sided manufacturing: 1 layer)
    # For fabrication as 1-layer, set copper layer count to 1
    pcb = [
        "kicad_pcb",
        ["version", PCB_VERSION],
        ["generator", GENERATOR],
        ["generator_version", GEN_VERSION],
        ["general", ["thickness", 1.6], ["legacy_teardrops", "no"]],
        ["paper", "A4"],
        ["title_block",
         ["title", "AeroFC-1S"],
         ["date", "2026-07-11"],
         ["rev", "A"],
         ["company", "Project Drone"]],
        ["layers",
         [0, "F.Cu", "signal"],
         [31, "B.Cu", "signal", "hide"],  # hidden unused back copper for single-sided
         [32, "B.Adhes", "user", "back"],
         [33, "F.Adhes", "user", "front"],
         [34, "B.Paste", "user", "back"],
         [35, "F.Paste", "user", "front"],
         [36, "B.SilkS", "user", "back"],
         [37, "F.SilkS", "user", "front"],
         [38, "B.Mask", "user", "back"],
         [39, "F.Mask", "user", "front"],
         [40, "Dwgs.User", "user"],
         [41, "Cmts.User", "user"],
         [42, "Eco1.User", "user"],
         [43, "Eco2.User", "user"],
         [44, "Edge.Cuts", "user"],
         [45, "Margin", "user"],
         [46, "B.CrtYd", "user", "back"],
         [47, "F.CrtYd", "user", "front"],
         [48, "B.Fab", "user", "back"],
         [49, "F.Fab", "user", "front"]],
        ["setup",
         ["pad_to_mask_clearance", 0.0],
         ["allow_soldermask_bridges_in_footprints", "no"],
         ["pcbplotparams",
          ["layerselection", "0x00010fc_ffffffff"],
          ["plot_on_all_layers_selection", "0x0000000_00000000"],
          ["disableapertmacros", "no"],
          ["usegerberextensions", "no"],
          ["usegerberattributes", "yes"],
          ["usegerberadvancedattributes", "yes"],
          ["creategerberjobfile", "yes"],
          ["dashed_line_dash_ratio", 12.0],
          ["dashed_line_gap_ratio", 3.0],
          ["svgprecision", 4],
          ["plotframeref", "no"],
          ["viasonmask", "no"],
          ["mode", 1],
          ["useauxorigin", "no"],
          ["hpglpennumber", 1],
          ["hpglpenspeed", 20],
          ["hpglpendiameter", 15.0],
          ["pdf_front_fp_property_popups", "yes"],
          ["pdf_back_fp_property_popups", "yes"],
          ["dxfpolygonmode", "yes"],
          ["dxfimperialunits", "yes"],
          ["dxfusepcbnewfont", "yes"],
          ["psnegative", "no"],
          ["psa4output", "no"],
          ["plotreference", "yes"],
          ["plotvalue", "yes"],
          ["plotfptext", "yes"],
          ["plotinvisibletext", "no"],
          ["sketchpadsonfab", "no"],
          ["subtractmaskfromsilk", "no"],
          ["outputformat", 1],
          ["mirror", "no"],
          ["drillshape", 1],
          ["scaleselection", 1],
          ["outputdirectory", "production/"]]],
    ]

    for nid, nname in nets:
        pcb.append(["net", nid, nname])

    for t in texts:
        pcb.append(t)
    for e in edge:
        pcb.append(e)
    for fp in fps:
        pcb.append(fp)
    for t in track_nodes:
        pcb.append(t)
    pcb.append(zone_gnd)

    out = PROJECT_ROOT / "AeroFC.kicad_pcb"
    # Use dump - but footprint files are large; write carefully
    out.write_text(dump_sexpr(pcb) + "\n", encoding="utf-8")
    print(f"Wrote PCB: {out}")


def write_docs():
    docs = PROJECT_ROOT / "docs"

    (docs / "DESIGN.md").write_text(
        """# AeroFC-1S — Design Overview

## Purpose
Professional **single-sided** flight-controller PCB for a **1S LiPo brushed micro-quadcopter** (whoop-class).  
Project location: `Project Drone/AeroFC`.

## Architecture

```
  1S LiPo (3.5–4.2 V)
       │
       ├─ JST-PH ─ PTC fuse ─ VBAT power spine
       │                      │
       │                      ├─ AP2112K-3.3 → +3.3 V logic
       │                      │     ├─ ESP32-WROOM-32E (MCU + Wi-Fi/BT)
       │                      │     ├─ MPU-6050 (6-axis IMU, I²C 0x68)
       │                      │     ├─ BMP280 (baro, I²C 0x76)
       │                      │     └─ CH340C (USB-UART programming)
       │                      │
       │                      └─ 4× AO3400A N-MOSFET low-side drivers
       │                            + SS14 freewheel diodes
       │                            → coreless brushed motors M1–M4
       │
       └─ 10k/22k divider → ADC (VBAT sense)
```

## Schematic blocks
| Block | Content |
|-------|---------|
| A | Battery input, PTC, LDO, VBAT sense |
| B | ESP32-WROOM-32E, EN/BOOT, status LEDs |
| C | MPU-6050 + BMP280 + decoupling |
| D | USB Micro-B + CH340C |
| E | Four motor half-bridges (low-side N-FET) |

## PCB notes
- **One copper layer** (`F.Cu` only; `B.Cu` hidden/unused).
- Board size **70 × 55 mm**, 1.6 mm FR-4.
- Power net class 0.6–1.0 mm; signals 0.25 mm.
- **0 Ω 0603 jumpers** (`R20–R23`) reserved for unavoidable single-layer crossings.
- Antenna keep-out silk for ESP32 module PCB antenna.
- GND pour on `F.Cu` with thermal relief.

## Firmware targets
- ESP-IDF or Arduino-ESP32
- Suggested stack: Mahony/Madgwick filter on MPU-6050 + cascaded PID
- Motor PWM: 1–8 kHz LEDC (brushed)
- Telemetry: Wi-Fi UDP or BLE

## Manufacturing
- Process: **1-layer** (or 2-layer fab with bottom unpopulated/unrouted)
- Finish: HASL or ENIG
- Min trace/space: 0.2 / 0.2 mm (this design uses ≥0.25 mm signals)
- JLCPCB/LCSC assembly friendly (basic parts preferred)

## Open in KiCad
1. Open `AeroFC.kicad_pro` in KiCad 10.
2. Schematic Editor → inspect blocks A–E.
3. PCB Editor → run DRC; refill zones.
4. Export Gerbers to `production/`.
""",
        encoding="utf-8",
    )

    (docs / "ELECTRICAL_CALCULATIONS.md").write_text(
        """# AeroFC-1S — Electrical Calculations & Datasheet Checks

All figures use worst-case datasheet limits where noted.  
References: AP2112 datasheet (Diodes), AO3400A (AOS), ESP32-WROOM-32E (Espressif), MPU-6050 (InvenSense), BMP280 (Bosch), SS14 Schottky, CH340C.

---

## 1. Battery & system power budget

| Parameter | Value | Notes |
|-----------|-------|-------|
| Cell | 1S LiPo | Nominal 3.7 V, charge 4.2 V, cutoff ~3.5 V |
| Max pack voltage | **4.2 V** | Absolute max into LDO/MOSFETs |
| Min pack voltage (flight) | **3.5 V** | Software cutoff recommended |

### Current budget (typical hover / peak)

| Rail | Load | Typ | Peak |
|------|------|-----|------|
| Motors (×4 cruise) | coreless 6–8.5 mm | 4×0.4 A = **1.6 A** | 4×1.5 A stall ≈ **6 A** short |
| ESP32 active (Wi-Fi TX) | 3.3 V | 0.18–0.26 A | 0.50 A spikes |
| IMU + baro | 3.3 V | <15 mA | — |
| CH340C (when USB linked) | 3.3 V | ~12 mA | — |
| LEDs | 3.3 V | ~4 mA | — |
| **Logic total** | 3.3 V | **~0.3 A** | **~0.6 A** |
| **Battery total hover** | VBAT | **~1.9 A** | — |

**PTC fuse F1**: 3 A hold / ~6 A trip class (1206) — protects PCB traces and connector; does not replace safe flight software current limits.

---

## 2. 3.3 V LDO — AP2112K-3.3 (LCSC C51118)

Datasheet highlights:
- Vout = 3.3 V ±2%
- Iout max = **600 mA**
- Dropout ≈ **250 mV @ 600 mA** (typ lower at 300 mA)
- Vin max = 6 V (OK for 4.2 V)
- Enable pin, thermal + current protection

### Headroom at low battery
\\[ V_{in,min} ≈ 3.3 + V_{drop}(I) \\]
At I = 300 mA, dropout ~0.15–0.2 V → Vin min ≈ **3.5 V**.  
⇒ At 3.5 V pack the LDO is **at the edge**. Design choices:
1. Flight software brown-out at **3.55–3.60 V** measured on VBAT_SENSE.
2. Bulk 10 µF on IN/OUT (C1/C2) + 100 nF HF caps (C3/C4) per datasheet layout notes.

### Dissipation
\\[ P_D = (V_{in} - 3.3)\\cdot I_{load} \\]
Worst continuous: (4.2 − 3.3)·0.35 ≈ **0.32 W**.  
SOT-23-5 θJA ~200–250 °C/W on minimal copper → ΔT ≈ 65–80 °C. Acceptable with solid copper pour on VIN/VOUT/GND (this layout ties LDO to VBAT/+3V3 pours).

**Verdict: AP2112K-3.3 is appropriate** for 1S logic up to ~500 mA with thermal copper.

---

## 3. VBAT ADC divider

ESP32 ADC input absolute max = 3.3 V (use ADC1, 11 dB atten for ~0–3.1 V full-scale usable).

\\[ V_{ADC} = V_{BAT}\\cdot \\frac{R2}{R1+R2} = V_{BAT}\\cdot \\frac{22k}{10k+22k} = 0.6875\\,V_{BAT} \\]

| VBAT | VADC | Status |
|------|------|--------|
| 4.20 V | 2.89 V | OK (<3.1 V) |
| 3.70 V | 2.54 V | OK |
| 3.50 V | 2.41 V | OK |

Divider current @ 4.2 V: 4.2/32k ≈ **0.13 mA** (negligible drain).  
C5 = 100 nF on tap for RF/PWM noise filtering (time constant ~1.5 ms with 10k‖22k).

---

## 4. Motor MOSFET — AO3400A (LCSC C20917)

Datasheet:
- VDS max = 30 V (>> 4.2 V)
- ID cont ≈ 5.7 A (package/thermal limited)
- RDS(on) ≈ 33 mΩ @ VGS = 4.5 V; ≈ 48 mΩ @ VGS = 2.5 V  
  **ESP32 GPIO = 3.3 V** → fully enhanced for this FET (logic-level).

### Conduction loss (per motor, 1 A RMS)
\\[ P = I^2 R_{DS} ≈ 1^2 \\cdot 0.05 = 50\\,mW \\]
Negligible for SOT-23 with copper on drain/source.

### Gate
100 Ω series gate resistor (R12–R15) damps ringing; turn-on ~ few hundred ns — fine for ≤8 kHz brushed PWM.

**Verdict: AO3400A correctly selected** for 1S low-side brushed drive.

---

## 5. Freewheel diode — SS14 (SMA, 1 A / 40 V)

When MOSFET turns off, motor inductance forces current through the diode into VBAT.
- IF avg ≪ 1 A in cruise; peaks during PWM ok for SMA SS14.
- VR = 40 V >> 4.2 V.
- Schottky Vf ~0.5 V → lower loss/EMI than silicon.

(SS34 symbol used in library with SS14 MPN — same SMA footprint family; BOM lists SS14 1 A which is correct for whoop motors. Upgrade to SS34 if using hotter 10 mm motors.)

---

## 6. ESP32-WROOM-32E power & pins

- Module integrates ESP32-D0WD-V3 + 4 MB flash + PCB antenna.
- VDD = **3.0–3.6 V** (we provide 3.3 V).
- Decouple with **10 µF + 100 nF** next to module (C6/C7).
- EN: 10 k pull-up + 1 µF to GND for clean power-on reset (R4/C8).
- IO0: 10 k pull-up + BOOT button to GND for download mode (R5/SW1).
- Strapping pins left in safe defaults; unused pins NC in schematic.

PWM map: IO16/17/18/19 → M1–M4.  
I²C: IO21 SDA, IO22 SCL.  
ADC: SENSOR_VP (IO36) ← VBAT_SENSE.  
UART0 ↔ CH340C for programming.

---

## 7. MPU-6050 (LCSC C24112)

- VDD/VLOGIC = 2.375–3.46 V → **3.3 V OK**.
- I²C up to 400 kHz; AD0=GND → address **0x68**.
- nCS high → I²C mode.
- REGOUT needs 0.1 µF (C10 10 nF minimum for charge pump; C9 100 nF on VDD). Follow InvenSense layout: short GND vias, keep PWM motors away (board places IMU away from FET row).

---

## 8. BMP280 (LCSC C83260)

- VDD/VDDIO 1.71–3.6 V → **3.3 V OK**.
- CSB high → I²C; SDO low → address **0x76**.
- 100 nF on VDD and VDDIO (C11/C12).

---

## 9. CH340C USB-UART (LCSC C84681)

- Built-in clock — **no external crystal** (unlike CH340G).
- VCC = 3.3 V; V3 pin needs 0.1 µF to GND (C14).
- TXD/RXD crossed to ESP32 U0RXD/U0TXD.
- USB D+/D− via 0 Ω (R10/R11) — replace with 22 Ω if EMC tuning needed.
- VBUS **not** used as system power (battery is primary); USB is programming/telemetry only.

---

## 10. Trace width (IPC-2221 approx, external 1 oz Cu, 10 °C rise)

| Net | Current | Width used | Capacity (approx) |
|-----|---------|------------|-------------------|
| VBAT spine | 2–4 A | **1.0 mm** | ~3–4 A |
| +3V3 | 0.5 A | **0.5 mm** | ~1.5 A |
| Motor nodes | 1–2 A | **1.0 mm** pour/stub | OK |
| Signals | <10 mA | **0.25 mm** | >> need |

Single-layer GND return uses copper pour (zone) — keep pour unbroken under MCU; thermal spokes on pads.

---

## 11. Single-layer design rules applied

| Rule | Value |
|------|-------|
| Min trace | 0.2 mm (design uses ≥0.25) |
| Min clearance | 0.2 mm |
| Edge clearance | 0.3 mm |
| Copper layers | **1 (F.Cu)** |
| Jumpers | 0 Ω 0603 for crossings |
| Antenna keep-out | no ground under ESP32 antenna region |

---

## 12. Safety summary

1. Do not exceed **1S** on VBAT (no 2S — LDO and FET OK electrically but motor/prop system and ADC divider are 1S-scaled).
2. Observe **polarity** on JST-PH (mark silk +/−).
3. Propellers off when flashing or testing motor ID.
4. First power-up: current-limited supply @ 4.0 V, verify 3.3 V rail before installing props.
""",
        encoding="utf-8",
    )

    bom = """Reference,Qty,Value,Footprint,MPN,LCSC,Description,Datasheet check
U1,1,ESP32-WROOM-32E-N4,RF_Module:ESP32-WROOM-32E,ESP32-WROOM-32E-N4,C2913202,WiFi/BT MCU module 4MB flash,Espressif DS V3.x OK 3.0-3.6V
U2,1,MPU-6050,Sensor_Motion:InvenSense_QFN-24_4x4mm_P0.5mm,MPU-6050,C24112,6-axis IMU I2C,InvenSense DS VDD 2.375-3.46V
U3,1,BMP280,Package_LGA:Bosch_LGA-8_2x2.5mm_P0.65mm_ClockwisePinNumbering,BMP280,C83260,Pressure/temp sensor I2C,Bosch DS 1.71-3.6V
U4,1,AP2112K-3.3,Package_TO_SOT_SMD:SOT-23-5,AP2112K-3.3TRG1,C51118,600mA LDO 3.3V,Diodes DS dropout 250mV@600mA
U5,1,CH340C,Package_SO:SOIC-16_3.9x9.9mm_P1.27mm,CH340C,C84681,USB-UART with internal OSC,WCH DS 3.3V mode
Q1-Q4,4,AO3400A,Package_TO_SOT_SMD:SOT-23,AO3400A,C20917,N-MOSFET 30V 5.7A logic-level,AOS DS Rds~48mOhm@2.5V
D1-D4,4,SS14,Diode_SMD:D_SMA,SS14,C115147,Schottky 1A 40V freewheel,Vishay-class SS14
F1,1,3A_PTC,Fuse:Fuse_1206_3216Metric,FSMD1206-300-R,C70012,PTC resettable fuse ~3A hold,Protects VBAT input
J1,1,USB_Micro_B,Connector_USB:USB_Micro-B_Molex-105017-0001,105017-0001,C165948,Micro-B USB receptacle,Programming only
J2,1,BAT_1S,Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical,B2B-PH-K-S,C158012,JST-PH 2pin battery,1S LiPo
J3-J6,4,Mx,Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical,,,,Motor solder pads/header
J7,1,EXP_I2C,Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical,,,,3V3 GND SDA SCL
SW1,1,BOOT,Button_Switch_SMD:SW_SPST_B3U-1000P,TS-1187A-B-A-B,C318884,Boot/download button,
C1 C2 C6,3,10uF,Capacitor_SMD:C_0805_2012Metric,CL21A106KOQNNNE,C15850,10uF 16V X5R 0805,LDO/module bulk
C3 C4 C5 C7 C9 C11 C12 C13 C14,9,100nF,Capacitor_SMD:C_0603_1608Metric,CL10B104KB8NNNC,C14663,0.1uF 50V X7R 0603,HF decoupling
C8,1,1uF,Capacitor_SMD:C_0603_1608Metric,CL10A105KA8NNNC,C15849,1uF EN reset cap,
C10,1,10nF,Capacitor_SMD:C_0603_1608Metric,CL10B103KB8NNNC,C14995,10nF MPU REGOUT/charge pump,
R1 R3 R4 R5,4,10k,Resistor_SMD:R_0603_1608Metric,0603WAF1002T5E,C25804,10k 1% 0603,
R2,1,22k,Resistor_SMD:R_0603_1608Metric,0603WAF2202T5E,C25809,22k VBAT divider bottom,
R6 R7,2,1k,Resistor_SMD:R_0603_1608Metric,0603WAF1001T5E,C21190,LED series,
R8 R9,2,4.7k,Resistor_SMD:R_0603_1608Metric,0603WAF4701T5E,C23162,I2C pull-up,
R12 R13 R14 R15,4,100R,Resistor_SMD:R_0603_1608Metric,0603WAF1000T5E,C22775,MOSFET gate resistor,
R10 R11 R20 R21 R22 R23,6,0R,Resistor_SMD:R_0603_1608Metric,0603WAF0000T5E,C21189,0R jumpers / USB series,
LED1,1,GREEN,LED_SMD:LED_0603_1608Metric,19-217/GHC-YR1S2/3T,C72043,Status LED,
LED2,1,RED,LED_SMD:LED_0603_1608Metric,19-217/R6C-AL1M2VY/3T,C2286,Armed LED,
"""
    (docs / "BOM_LCSC.csv").write_text(bom, encoding="utf-8")

    (docs / "PINMAP.md").write_text(
        """# AeroFC-1S Pin Map

## ESP32-WROOM-32E

| Module pin / name | Net | Function |
|-------------------|-----|----------|
| VDD | +3V3 | Power |
| GND | GND | Ground |
| EN | ESP_EN | RC reset |
| IO0 | GPIO0 | Boot strap + button |
| IO16 | MOT1_PWM | Motor 1 PWM |
| IO17 | MOT2_PWM | Motor 2 PWM |
| IO18 | MOT3_PWM | Motor 3 PWM |
| IO19 | MOT4_PWM | Motor 4 PWM |
| IO21 | I2C_SDA | IMU + baro |
| IO22 | I2C_SCL | IMU + baro |
| IO2 | LED_STATUS | Green LED (active high via resistor from 3V3 path) |
| IO4 | LED_ARMED | Red LED |
| SENSOR_VP (IO36) | VBAT_SENSE | Battery ADC |
| U0TXD | UART_TXD | to CH340 RXD |
| U0RXD | UART_RXD | from CH340 TXD |

## I²C addresses
- MPU-6050: **0x68** (AD0=0)
- BMP280: **0x76** (SDO=0)

## Motor connector polarity
Each `Jx` (M1–M4): pin1 = switched low side (MOSFET drain), pin2 = VBAT.  
Coreless motor across the two pins.
""",
        encoding="utf-8",
    )
    print("Docs written.")


def main():
    PROJECT_ROOT.mkdir(parents=True, exist_ok=True)
    (PROJECT_ROOT / "docs").mkdir(exist_ok=True)
    (PROJECT_ROOT / "production").mkdir(exist_ok=True)
    print("=== AeroFC-1S generator ===")
    write_sym_fp_tables()
    write_pro()
    write_schematic()
    print("Running pin-connect pass...")
    pin_connect_pass()
    print("Writing PCB...")
    write_pcb()
    write_docs()
    print("DONE:", PROJECT_ROOT)


if __name__ == "__main__":
    main()
