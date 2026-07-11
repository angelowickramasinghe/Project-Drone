#!/usr/bin/env python3
"""
Rebuild AeroFC PCB with:
  - nets assigned to every pad from schematic netlist
  - tracks connecting pad centers (single-sided F.Cu)
  - non-overlapping placement
  - full Gerber + drill + docs export
"""
from __future__ import annotations

import math
import re
import subprocess
import uuid
import zipfile
from collections import defaultdict
from pathlib import Path

PROJECT = Path("/Users/angelowickramasinghe/Documents/Grok/Project Drone/AeroFC")
FP_DIR = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")
KICAD = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
OUT_GERB = PROJECT / "production" / "gerbers"
SHEET = "e63e39d7-6ac0-4ffd-8aa3-1841a4541b55"

W, H = 100.0, 75.0


def uid() -> str:
    return str(uuid.uuid4())


def extract_balanced(text: str, start: int) -> str:
    d = 0
    j = start
    in_str = False
    while j < len(text):
        c = text[j]
        if in_str:
            if c == "\\":
                j += 2
                continue
            if c == '"':
                in_str = False
            j += 1
            continue
        if c == '"':
            in_str = True
        elif c == "(":
            d += 1
        elif c == ")":
            d -= 1
            if d == 0:
                return text[start : j + 1]
        j += 1
    raise RuntimeError("unbalanced")


def strip_zones_and_crtyd(raw: str, shrink_esp: bool) -> str:
    # strip zones
    out, i = [], 0
    while True:
        m = re.search(r"\(zone\b", raw[i:])
        if not m:
            out.append(raw[i:])
            break
        s = i + m.start()
        b = extract_balanced(raw, s)
        out.append(raw[i:s])
        i = s + len(b)
    raw = "".join(out)
    if shrink_esp:
        out, i = [], 0
        while True:
            m = re.search(r"\(fp_(?:line|rect|poly|circle|arc)\b", raw[i:])
            if not m:
                out.append(raw[i:])
                break
            s = i + m.start()
            b = extract_balanced(raw, s)
            if "CrtYd" in b:
                out.append(raw[i:s])
                i = s + len(b)
            else:
                out.append(raw[i : s + len(b)])
                i = s + len(b)
        raw = "".join(out)
        cr = f'''
\t(fp_rect
\t\t(start -9.50 -6.50)
\t\t(end 9.50 13.00)
\t\t(stroke
\t\t\t(width 0.05)
\t\t\t(type default)
\t\t)
\t\t(fill no)
\t\t(layer "F.CrtYd")
\t\t(uuid "{uid()}")
\t)
'''
        raw = raw.rstrip()
        if raw.endswith(")"):
            raw = raw[:-1] + cr + ")\n"
    return raw


def parse_netlist(path: Path):
    """Return net_id->name, and (ref,pin)->(net_id,name), and ref->footprint."""
    text = path.read_text()
    # components footprints
    fp_map = {}
    for m in re.finditer(
        r'\(comp\s*\n\s*\(ref "([^"]+)"\)\s*\n\s*\(value "([^"]*)"\)\s*\n\s*\(footprint "([^"]*)"\)',
        text,
    ):
        fp_map[m.group(1)] = (m.group(2), m.group(3))
    # also value-only if footprint elsewhere
    for m in re.finditer(r'\(comp\n\s*\(ref "([^"]+)"\)\n\s*\(value "([^"]*)"\)', text):
        if m.group(1) not in fp_map:
            fp_map[m.group(1)] = (m.group(2), "")

    # nets section
    nets_idx = text.find("(nets")
    nets_blob = text[nets_idx:]
    net_id_to_name = {}
    pin_to_net = {}  # (ref, pin) -> (net_id, name)
    net_nodes = defaultdict(list)  # net_id -> [(ref, pin)]

    for m in re.finditer(
        r'\(net\n\s*\(code "(\d+)"\)\n\s*\(name "([^"]*)"\)([\s\S]*?)(?=\n\s*\(net\n|\n\s*\)\s*\n?\s*\)\s*$)',
        nets_blob,
    ):
        code = int(m.group(1))
        name = m.group(2)
        body = m.group(3)
        # skip unconnected placeholder nets that are empty names sometimes
        net_id_to_name[code] = name
        for n in re.finditer(r'\(node\n\s*\(ref "([^"]+)"\)\n\s*\(pin "([^"]+)"\)', body):
            ref, pin = n.group(1), n.group(2)
            pin_to_net[(ref, pin)] = (code, name)
            net_nodes[code].append((ref, pin))

    return net_id_to_name, pin_to_net, net_nodes, fp_map


# Placement: ref -> (x, y, rot)
PLACEMENT = {
    # USB / CH340
    "J1": (10, 10, 0),
    "U5": (26, 12, 0),
    "C13": (36, 6, 0),
    "C14": (40, 6, 0),
    "R10": (16, 18, 0),
    "R11": (20, 18, 0),
    # Power
    "J2": (58, 8, 0),
    "F1": (68, 8, 0),
    "U4": (82, 12, 0),
    "C1": (74, 12, 0),
    "C2": (90, 12, 0),
    "C3": (90, 18, 0),
    "C4": (74, 18, 0),
    "R3": (82, 6, 0),
    "R1": (94, 24, 0),
    "R2": (94, 30, 0),
    "C5": (94, 20, 0),
    # ESP32
    "U1": (48, 38, 0),
    "C6": (32, 34, 0),
    "C7": (32, 40, 0),
    "R4": (32, 46, 0),
    "C8": (32, 52, 0),
    "R5": (66, 28, 0),
    "SW1": (72, 28, 0),
    "LED1": (42, 56, 0),
    "R6": (47, 56, 0),
    "LED2": (54, 56, 0),
    "R7": (59, 56, 0),
    "R8": (66, 56, 0),
    "R9": (71, 56, 0),
    "R20": (34, 56, 0),
    "R21": (38, 56, 0),
    "R22": (30, 56, 0),
    "R23": (26, 56, 0),
    # Sensors
    "U2": (84, 40, 0),
    "U3": (84, 52, 0),
    "C9": (92, 34, 0),
    "C10": (92, 42, 0),
    "C11": (92, 48, 0),
    "C12": (92, 54, 0),
    "J7": (6, 42, 90),
    # Motors
    "R12": (10, 64, 0),
    "Q1": (16, 64, 0),
    "D1": (24, 64, 0),
    "J3": (16, 71, 0),
    "R13": (34, 64, 0),
    "Q2": (40, 64, 0),
    "D2": (48, 64, 0),
    "J4": (40, 71, 0),
    "R14": (58, 64, 0),
    "Q3": (64, 64, 0),
    "D3": (72, 64, 0),
    "J5": (64, 71, 0),
    "R15": (82, 64, 0),
    "Q4": (88, 64, 0),
    "D4": (95, 64, 0),
    "J6": (88, 71, 0),
}

# Default footprints if netlist missing
DEFAULT_FP = {
    "J1": "Connector_USB:USB_Micro-B_Molex-105017-0001",
    "U5": "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm",
    "U1": "RF_Module:ESP32-WROOM-32E",
    "U2": "Sensor_Motion:InvenSense_QFN-24_4x4mm_P0.5mm",
    "U3": "Package_LGA:Bosch_LGA-8_2x2.5mm_P0.65mm_ClockwisePinNumbering",
    "U4": "Package_TO_SOT_SMD:SOT-23-5",
    "Q1": "Package_TO_SOT_SMD:SOT-23",
    "Q2": "Package_TO_SOT_SMD:SOT-23",
    "Q3": "Package_TO_SOT_SMD:SOT-23",
    "Q4": "Package_TO_SOT_SMD:SOT-23",
    "D1": "Diode_SMD:D_SMA",
    "D2": "Diode_SMD:D_SMA",
    "D3": "Diode_SMD:D_SMA",
    "D4": "Diode_SMD:D_SMA",
    "F1": "Fuse:Fuse_1206_3216Metric",
    "J2": "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical",
    "J3": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
    "J4": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
    "J5": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
    "J6": "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical",
    "J7": "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical",
    "SW1": "Button_Switch_SMD:SW_SPST_B3U-1000P",
    "LED1": "LED_SMD:LED_0603_1608Metric",
    "LED2": "LED_SMD:LED_0603_1608Metric",
}


def load_fp_lib(lib_id: str) -> str:
    if ":" not in lib_id:
        raise ValueError(lib_id)
    lib, name = lib_id.split(":", 1)
    path = FP_DIR / f"{lib}.pretty" / f"{name}.kicad_mod"
    if not path.exists():
        matches = list((FP_DIR / f"{lib}.pretty").glob(f"*{name}*"))
        if not matches:
            raise FileNotFoundError(lib_id)
        path = matches[0]
    return path.read_text()


def build_footprint(
    ref: str,
    value: str,
    lib_id: str,
    x: float,
    y: float,
    rot: float,
    pin_to_net: dict,
    net_id_to_name: dict,
) -> tuple[str, dict]:
    """Return footprint sexpr and pad absolute positions {pad_num: (ax,ay)}."""
    raw = load_fp_lib(lib_id)
    lib, name = lib_id.split(":", 1)
    raw = re.sub(r'^\(footprint "[^"]*"', f'(footprint "{lib_id}"', raw, count=1)
    raw = re.sub(r"\n\t\(version \d+\)", "", raw)
    raw = re.sub(r'\n\t\(generator "[^"]*"\)', "", raw)
    raw = re.sub(r'\n\t\(generator_version "[^"]*"\)', "", raw)
    raw = strip_zones_and_crtyd(raw, shrink_esp="ESP32" in name)

    if re.search(r'\n\t\(layer "', raw):
        raw = re.sub(r'\n\t\(layer "[^"]*"\)', '\n\t(layer "F.Cu")', raw, count=1)
    else:
        raw = re.sub(r'(\(footprint "[^"]*"\n)', r'\1\t(layer "F.Cu")\n', raw, count=1)

    if re.search(r"\n\t\(at [-\d.]+", raw):
        raw = re.sub(r"\n\t\(at [-\d.]+ [-\d.]+(?: [-\d.]+)?\)", f"\n\t(at {x} {y} {rot})", raw, count=1)
    else:
        raw = re.sub(r'(\n\t\(layer "F.Cu"\))', rf"\1\n\t(at {x} {y} {rot})", raw, count=1)

    if re.search(r'\n\t\(uuid "', raw):
        raw = re.sub(r'\n\t\(uuid "[^"]*"\)', f'\n\t(uuid "{uid()}")', raw, count=1)
    else:
        raw = re.sub(r"(\n\t\(at [^\n]+\))", rf'\1\n\t(uuid "{uid()}")', raw, count=1)

    raw = re.sub(r'\(property "Reference" "[^"]*"', f'(property "Reference" "{ref}"', raw, count=1)
    raw = re.sub(r'\(property "Value" "[^"]*"', f'(property "Value" "{value}"', raw, count=1)

    # path for schematic link
    if "(path " in raw:
        raw = re.sub(r'\(path "[^"]*"\)', f'(path "/{SHEET}/{uid()}")', raw, count=1)
    else:
        raw = re.sub(r"(\n\t\(uuid [^\n]+\))", rf'\1\n\t(path "/{SHEET}/{uid()}")', raw, count=1)

    # Assign nets to pads + collect pad positions
    pad_abs = {}
    rad = math.radians(rot)
    cos_r, sin_r = math.cos(rad), math.sin(rad)

    def process_pad(m):
        full = m.group(0)
        start = m.start()
        # need full balanced pad
        return full  # placeholder

    # Walk pads with bracket matching
    result = []
    i = 0
    while True:
        m = re.search(r'\(pad "', raw[i:])
        if not m:
            result.append(raw[i:])
            break
        s = i + m.start()
        block = extract_balanced(raw, s)
        # pad number
        pm = re.match(r'\(pad "([^"]+)"', block)
        pad_num = pm.group(1) if pm else ""
        # local at
        at = re.search(r"\n\t\t\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", block)
        if not at:
            at = re.search(r"\(at ([-\d.]+) ([-\d.]+)(?: ([-\d.]+))?\)", block)
        lx = float(at.group(1)) if at else 0.0
        ly = float(at.group(2)) if at else 0.0
        # rotate local pad offset
        rx = lx * cos_r - ly * sin_r
        ry = lx * sin_r + ly * cos_r
        ax, ay = x + rx, y + ry
        pad_abs[pad_num] = (ax, ay)

        # net assignment
        key = (ref, pad_num)
        net_info = pin_to_net.get(key)
        # strip existing net
        block2 = re.sub(r"\n\t\t\(net \d+ \"[^\"]*\"\)", "", block)
        block2 = re.sub(r"\n\t\(net \d+ \"[^\"]*\"\)", "", block2)
        if net_info:
            nid, nname = net_info
            # insert net before closing of pad
            insert = f'\n\t\t(net {nid} "{nname}")'
            # pad block ends with )
            if block2.rstrip().endswith(")"):
                block2 = block2.rstrip()[:-1] + insert + "\n\t)"
        result.append(raw[i:s])
        result.append(block2)
        i = s + len(block)

    raw = "".join(result)
    # indent whole footprint one tab for board
    indented = "\n".join("\t" + ln if ln else ln for ln in raw.splitlines())
    return indented, pad_abs


def route_nets(net_nodes, net_id_to_name, pad_positions):
    """
    pad_positions: (ref, pin) -> (x,y)
    Returns track sexpr list. Single-layer chain routing + Manhattan for power.
    """
    tracks = []
    POWER = {"GND", "+3V3", "VBAT", "VBAT_IN"}
    MOTOR = {"MOT1", "MOT2", "MOT3", "MOT4", "MOT1_PWM", "MOT2_PWM", "MOT3_PWM", "MOT4_PWM"}

    def width_for(name):
        if name in ("VBAT", "VBAT_IN") or name.startswith("MOT") and not name.endswith("PWM"):
            return 0.8
        if name in ("GND", "+3V3"):
            return 0.5
        return 0.25

    def add_seg(x1, y1, x2, y2, net_id, w):
        if abs(x1 - x2) < 0.01 and abs(y1 - y2) < 0.01:
            return
        tracks.append(
            f'''\t(segment
\t\t(start {x1:.4f} {y1:.4f})
\t\t(end {x2:.4f} {y2:.4f})
\t\t(width {w})
\t\t(layer "F.Cu")
\t\t(net {net_id})
\t\t(uuid "{uid()}")
\t)'''
        )

    def manhattan(a, b, net_id, w):
        x1, y1 = a
        x2, y2 = b
        # L-shape: horizontal then vertical (or via mid if needed)
        if abs(x1 - x2) < 0.05:
            add_seg(x1, y1, x2, y2, net_id, w)
        elif abs(y1 - y2) < 0.05:
            add_seg(x1, y1, x2, y2, net_id, w)
        else:
            # choose corner
            add_seg(x1, y1, x2, y1, net_id, w)
            add_seg(x2, y1, x2, y2, net_id, w)

    for net_id, nodes in sorted(net_nodes.items()):
        name = net_id_to_name.get(net_id, "")
        if not name or name.startswith("unconnected") or name == "":
            continue
        # collect points
        pts = []
        for ref, pin in nodes:
            # skip power symbols not on board
            if ref.startswith("#"):
                continue
            if (ref, pin) in pad_positions:
                pts.append(pad_positions[(ref, pin)])
            # multipin: some refs may have pin numbers like compound - skip missing
        # unique points
        uniq = []
        for p in pts:
            if not any(abs(p[0] - q[0]) < 0.05 and abs(p[1] - q[1]) < 0.05 for q in uniq):
                uniq.append(p)
        if len(uniq) < 2:
            continue
        w = width_for(name)
        # nearest-neighbor chain
        remaining = uniq[:]
        cur = remaining.pop(0)
        while remaining:
            remaining.sort(key=lambda p: (p[0] - cur[0]) ** 2 + (p[1] - cur[1]) ** 2)
            nxt = remaining.pop(0)
            manhattan(cur, nxt, net_id, w)
            cur = nxt

    return tracks


def main():
    PROJECT.mkdir(parents=True, exist_ok=True)
    (PROJECT / "docs").mkdir(exist_ok=True)
    (PROJECT / "production").mkdir(exist_ok=True)
    OUT_GERB.mkdir(parents=True, exist_ok=True)

    # Export fresh netlist
    net_path = PROJECT / "docs" / "AeroFC.net"
    r = subprocess.run(
        [KICAD, "sch", "export", "netlist", str(PROJECT / "AeroFC.kicad_sch"),
         "-o", str(net_path), "--format", "kicadsexpr"],
        capture_output=True, text=True,
    )
    print("netlist export", r.returncode, r.stderr[:120] if r.stderr else "ok")

    net_id_to_name, pin_to_net, net_nodes, fp_map = parse_netlist(net_path)
    print(f"nets={len(net_id_to_name)} pin_maps={len(pin_to_net)} comps={len(fp_map)}")

    # Build footprints for all placed refs
    fp_blocks = []
    pad_positions = {}  # (ref,pin)->(x,y)

    # power symbols not on PCB - skip #PWR etc
    board_refs = [r for r in PLACEMENT if not r.startswith("#")]

    for ref in board_refs:
        x, y, rot = PLACEMENT[ref]
        value, lib_id = fp_map.get(ref, (ref, DEFAULT_FP.get(ref, "")))
        if not lib_id:
            lib_id = DEFAULT_FP.get(ref, "")
        if not lib_id:
            print("SKIP no footprint", ref)
            continue
        try:
            block, pads = build_footprint(ref, value, lib_id, x, y, rot, pin_to_net, net_id_to_name)
            fp_blocks.append(block)
            for pin, pos in pads.items():
                pad_positions[(ref, pin)] = pos
            assigned = sum(1 for (r, p) in pin_to_net if r == ref and p in pads)
            print(f"  {ref:5} pads={len(pads):3} nets_assigned={assigned}")
        except Exception as e:
            print(f"  FAIL {ref}: {e}")

    tracks = route_nets(net_nodes, net_id_to_name, pad_positions)
    print(f"tracks={len(tracks)} pad_positions={len(pad_positions)}")

    # nets list for board (include all from netlist)
    net_lines = ['\t(net 0 "")']
    for nid in sorted(net_id_to_name):
        net_lines.append(f'\t(net {nid} "{net_id_to_name[nid]}")')
    nets_txt = "\n".join(net_lines)

    silk = ""
    for x, y, t in [
        (16, 69, "M1"), (40, 69, "M2"), (64, 69, "M3"), (88, 69, "M4"),
        (10, 4, "USB"), (58, 4, "BAT 1S"), (84, 34, "IMU"), (84, 58, "BARO"),
        (48, 22, "ANTENNA KEEP-OUT"),
    ]:
        silk += f'''\t(gr_text "{t}"
\t\t(at {x} {y} 0)
\t\t(layer "F.SilkS")
\t\t(uuid "{uid()}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 0.85 0.85)
\t\t\t\t(thickness 0.12)
\t\t\t)
\t\t)
\t)
'''

    pcb = f'''(kicad_pcb
\t(version 20241229)
\t(generator "pcbnew")
\t(generator_version "9.0")
\t(general
\t\t(thickness 1.6)
\t\t(legacy_teardrops no)
\t)
\t(paper "A4")
\t(title_block
\t\t(title "AeroFC-1S")
\t\t(date "2026-07-11")
\t\t(rev "C")
\t\t(company "Project Drone")
\t\t(comment 1 "Netlist-connected single-sided PCB")
\t)
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(2 "B.Cu" signal hide)
\t\t(9 "F.Adhes" user "F.Adhesive")
\t\t(11 "B.Adhes" user "B.Adhesive")
\t\t(13 "F.Paste" user)
\t\t(15 "B.Paste" user)
\t\t(5 "F.SilkS" user "F.Silkscreen")
\t\t(7 "B.SilkS" user "B.Silkscreen")
\t\t(1 "F.Mask" user)
\t\t(3 "B.Mask" user)
\t\t(17 "Dwgs.User" user "User.Drawings")
\t\t(19 "Cmts.User" user "User.Comments")
\t\t(21 "Eco1.User" user "User.Eco1")
\t\t(23 "Eco2.User" user "User.Eco2")
\t\t(25 "Edge.Cuts" user)
\t\t(27 "Margin" user)
\t\t(31 "F.CrtYd" user "F.Courtyard")
\t\t(29 "B.CrtYd" user "B.Courtyard")
\t\t(35 "F.Fab" user)
\t\t(33 "B.Fab" user)
\t)
\t(setup
\t\t(pad_to_mask_clearance 0)
\t\t(allow_soldermask_bridges_in_footprints no)
\t\t(pcbplotparams
\t\t\t(layerselection 0x00010fc_ffffffff)
\t\t\t(plot_on_all_layers_selection 0x0000000_00000000)
\t\t\t(disableapertmacros no)
\t\t\t(usegerberextensions no)
\t\t\t(usegerberattributes yes)
\t\t\t(usegerberadvancedattributes yes)
\t\t\t(creategerberjobfile yes)
\t\t\t(dashed_line_dash_ratio 12.000000)
\t\t\t(dashed_line_gap_ratio 3.000000)
\t\t\t(svgprecision 4)
\t\t\t(plotframeref no)
\t\t\t(mode 1)
\t\t\t(useauxorigin no)
\t\t\t(hpglpennumber 1)
\t\t\t(hpglpenspeed 20)
\t\t\t(hpglpendiameter 15.000000)
\t\t\t(pdf_front_fp_property_popups yes)
\t\t\t(pdf_back_fp_property_popups yes)
\t\t\t(dxfpolygonmode yes)
\t\t\t(dxfimperialunits yes)
\t\t\t(dxfusepcbnewfont yes)
\t\t\t(psnegative no)
\t\t\t(psa4output no)
\t\t\t(plotreference yes)
\t\t\t(plotvalue yes)
\t\t\t(plotfptext yes)
\t\t\t(plotinvisibletext no)
\t\t\t(sketchpadsonfab no)
\t\t\t(subtractmaskfromsilk no)
\t\t\t(outputformat 1)
\t\t\t(mirror no)
\t\t\t(drillshape 1)
\t\t\t(scaleselection 1)
\t\t\t(outputdirectory "production/gerbers/")
\t\t)
\t)
{nets_txt}
\t(gr_rect
\t\t(start 0 0)
\t\t(end {W} {H})
\t\t(stroke
\t\t\t(width 0.1)
\t\t\t(type default)
\t\t)
\t\t(fill no)
\t\t(layer "Edge.Cuts")
\t\t(uuid "{uid()}")
\t)
\t(gr_text "AeroFC-1S REV C — CONNECTED"
\t\t(at 50 2.5 0)
\t\t(layer "F.SilkS")
\t\t(uuid "{uid()}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.3 1.3)
\t\t\t\t(thickness 0.2)
\t\t\t)
\t\t)
\t)
\t(gr_text "1S | SINGLE-SIDED F.Cu | NETLIST ROUTED"
\t\t(at 50 73.5 0)
\t\t(layer "F.SilkS")
\t\t(uuid "{uid()}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 0.75 0.75)
\t\t\t\t(thickness 0.11)
\t\t\t)
\t\t)
\t)
{silk}
{chr(10).join(fp_blocks)}
{chr(10).join(tracks)}
\t(zone
\t\t(net 3)
\t\t(net_name "GND")
\t\t(layer "F.Cu")
\t\t(uuid "{uid()}")
\t\t(hatch edge 0.5)
\t\t(connect_pads
\t\t\t(clearance 0.35)
\t\t)
\t\t(min_thickness 0.25)
\t\t(filled_areas_thickness no)
\t\t(fill
\t\t\t(thermal_gap 0.5)
\t\t\t(thermal_bridge_width 0.5)
\t\t)
\t\t(polygon
\t\t\t(pts
\t\t\t\t(xy 1.0 1.0) (xy {W-1.0} 1.0) (xy {W-1.0} {H-1.0}) (xy 1.0 {H-1.0})
\t\t\t)
\t\t)
\t)
\t(embedded_fonts no)
)
'''
    # Fix GND net id dynamically
    gnd_id = next((i for i, n in net_id_to_name.items() if n == "GND"), 3)
    pcb = pcb.replace('(net 3)\n\t\t(net_name "GND")', f'(net {gnd_id})\n\t\t(net_name "GND")')

    # paren balance
    d = 0
    instr = False
    i = 0
    while i < len(pcb):
        c = pcb[i]
        if instr:
            if c == "\\":
                i += 2
                continue
            if c == '"':
                instr = False
            i += 1
            continue
        if c == '"':
            instr = True
        elif c == "(":
            d += 1
        elif c == ")":
            d -= 1
        i += 1
    print("pcb depth", d)
    (PROJECT / "AeroFC.kicad_pcb").write_text(pcb)
    print("wrote PCB", len(pcb))

    # DRC
    r = subprocess.run(
        [KICAD, "pcb", "drc", str(PROJECT / "AeroFC.kicad_pcb"),
         "-o", str(PROJECT / "docs/drc_report.txt"), "--format", "report", "--severity-all"],
        capture_output=True, text=True,
    )
    print("DRC", r.returncode, (r.stderr or "ok")[:100])
    if (PROJECT / "docs/drc_report.txt").exists():
        drc = (PROJECT / "docs/drc_report.txt").read_text()
        from collections import Counter
        print("ERR", drc.count("; error"), "WARN", drc.count("; warning"))
        print(Counter(re.findall(r"\[([^\]]+)\]:", drc)).most_common(12))
        print("unconnected", drc.count("unconnected"))
        print("shorting", drc.count("shorting"))
        print("courtyard", drc.count("courtyards_overlap"))

    # Exports
    subprocess.run(
        [KICAD, "pcb", "export", "svg", str(PROJECT / "AeroFC.kicad_pcb"),
         "-o", str(PROJECT / "docs/AeroFC_pcb.svg"),
         "--layers", "F.Cu,F.SilkS,Edge.Cuts,F.Fab"],
        capture_output=True,
    )
    subprocess.run(
        [KICAD, "sch", "export", "pdf", str(PROJECT / "AeroFC.kicad_sch"),
         "-o", str(PROJECT / "docs/AeroFC_schematic.pdf")],
        capture_output=True,
    )
    subprocess.run(
        [KICAD, "sch", "export", "python-bom", str(PROJECT / "AeroFC.kicad_sch"),
         "-o", str(PROJECT / "docs/AeroFC_bom.xml")],
        capture_output=True,
    )
    subprocess.run(
        [KICAD, "pcb", "export", "pos", str(PROJECT / "AeroFC.kicad_pcb"),
         "-o", str(PROJECT / "production/AeroFC-top.pos"),
         "--side", "front", "--units", "mm", "--format", "csv"],
        capture_output=True,
    )

    # Gerbers
    for p in OUT_GERB.glob("*"):
        p.unlink()
    subprocess.run(
        [
            KICAD, "pcb", "export", "gerbers", str(PROJECT / "AeroFC.kicad_pcb"),
            "-o", str(OUT_GERB),
            "--layers", "F.Cu,F.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts",
            "--subtract-soldermask", "--use-drill-file-origin",
        ],
        check=True,
    )
    subprocess.run(
        [
            KICAD, "pcb", "export", "drill", str(PROJECT / "AeroFC.kicad_pcb"),
            "-o", str(OUT_GERB) + "/",
            "--format", "excellon",
            "--excellon-zeros-format", "decimal",
            "--excellon-units", "mm",
            "--generate-map", "--map-format", "gerberx2",
            "--drill-origin", "plot",
        ],
        check=True,
    )

    zip_path = PROJECT / "production" / "AeroFC_1S_RevC_Gerbers.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(OUT_GERB.iterdir()):
            zf.write(p, arcname=p.name)
            print(f"  GERBER {p.name:40} {p.stat().st_size}")
    print("ZIP", zip_path)

    # Connectivity summary
    connected_nets = 0
    for nid, nodes in net_nodes.items():
        name = net_id_to_name.get(nid, "")
        board_nodes = [(r, p) for r, p in nodes if r in PLACEMENT]
        if len(board_nodes) >= 2:
            found = sum(1 for r, p in board_nodes if (r, p) in pad_positions)
            if found >= 2:
                connected_nets += 1
    print(f"multi-node board nets with pads: {connected_nets}")

    # Write connectivity report
    report = ["# Connectivity report (Rev C)\n"]
    report.append(f"Netlist nets: {len(net_id_to_name)}\n")
    report.append(f"Pad positions: {len(pad_positions)}\n")
    report.append(f"Tracks: {len(tracks)}\n\n")
    report.append("| Net | Nodes on PCB | Routed |\n|-----|--------------|--------|\n")
    for nid in sorted(net_nodes, key=lambda i: net_id_to_name.get(i, "")):
        name = net_id_to_name[nid]
        nodes = [(r, p) for r, p in net_nodes[nid] if r in PLACEMENT]
        if not nodes:
            continue
        have = [(r, p) for r, p in nodes if (r, p) in pad_positions]
        routed = "yes" if len(have) >= 2 else ("single" if len(have) == 1 else "missing pads")
        report.append(f"| {name} | {len(nodes)} | {routed} |\n")
    (PROJECT / "docs" / "CONNECTIVITY.md").write_text("".join(report))
    print("done")


if __name__ == "__main__":
    main()
