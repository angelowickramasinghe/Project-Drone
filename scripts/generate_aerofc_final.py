#!/usr/bin/env python3
"""AeroFC-1S final KiCad project generator."""
from pathlib import Path
import re, uuid, math, subprocess, json

PROJECT = Path("/Users/angelowickramasinghe/Documents/Grok/Project Drone/AeroFC")
SYM_DIR = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols")
FP_DIR = Path("/Applications/KiCad/KiCad.app/Contents/SharedSupport/footprints")
KICAD = "/Applications/KiCad/KiCad.app/Contents/MacOS/kicad-cli"
SHEET = "e63e39d7-6ac0-4ffd-8aa3-1841a4541b55"

def uid():
    return str(uuid.uuid4())

def extract_symbol(lib_path, name):
    text = Path(lib_path).read_text(encoding="utf-8")
    m = re.search(rf'^\t\(symbol "{re.escape(name)}"', text, re.M)
    if not m:
        raise RuntimeError(f"{name} not in {lib_path}")
    start = text.find("(", m.start())
    depth = 0
    j = start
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
                return text[start : j + 1]
        j += 1
    raise RuntimeError("unbalanced")

def resolve_extends(raw, lib_path):
    m = re.search(r'\(extends "([^"]+)"\)', raw)
    if not m:
        return raw
    base = m.group(1)
    der = re.match(r'\(symbol "([^"]+)"', raw).group(1)
    base_raw = None
    try:
        base_raw = extract_symbol(lib_path, base)
    except Exception:
        for p in SYM_DIR.glob("*.kicad_sym"):
            try:
                base_raw = extract_symbol(p, base)
                lib_path = p
                break
            except Exception:
                pass
    if not base_raw:
        raise RuntimeError(base)
    base_raw = resolve_extends(base_raw, lib_path)
    out = re.sub(rf'\(symbol "{re.escape(base)}"', f'(symbol "{der}"', base_raw, count=1)
    out = re.sub(rf'\(symbol "{re.escape(base)}_', f'(symbol "{der}_', out)
    for prop in ("Value", "Footprint", "Datasheet", "Description", "ki_keywords", "ki_fp_filters"):
        dm = re.search(rf'\(property "{prop}" "([^"]*)"', raw)
        if dm:
            out = re.sub(rf'\(property "{prop}" "[^"]*"', f'(property "{prop}" "{dm.group(1)}"', out, count=1)
    out = re.sub(r'\(property "Value" "[^"]*"', f'(property "Value" "{der}"', out, count=1)
    return out

def embed_symbol(lib_file, name):
    path = SYM_DIR / lib_file
    raw = extract_symbol(path, name)
    raw = resolve_extends(raw, path)
    lib = lib_file.replace(".kicad_sym", "")
    lib_id = f"{lib}:{name}"
    short = re.match(r'\(symbol "([^"]+)"', raw).group(1)
    raw = re.sub(rf'\(symbol "{re.escape(short)}"', f'(symbol "{lib_id}"', raw, count=1)
    raw = raw.replace("(power global)", "(power)")
    raw = re.sub(r"\n[ \t]*\(in_pos_files yes\)", "", raw)
    raw = re.sub(r"\n[ \t]*\(duplicate_pin_numbers_are_jumpers no\)", "", raw)
    raw = re.sub(r"\n[ \t]*\(show_name no\)", "", raw)
    raw = re.sub(r"\n[ \t]*\(do_not_autoplace no\)", "", raw)
    raw = re.sub(
        r"(\(at [^\n]+\n)([ \t]*)\(hide yes\)\n([ \t]*)\(effects\n",
        r"\1\3(effects\n\3\t(hide yes)\n",
        raw,
    )
    lines = raw.splitlines()
    out = ["\t\t" + lines[0]] + ["\t" + ln for ln in lines[1:]]
    return "\n".join(out), lib_id

SPECS = [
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
    ("Device.kicad_sym", "Fuse"),
    ("power.kicad_sym", "GND"),
    ("power.kicad_sym", "+3V3"),
    ("power.kicad_sym", "PWR_FLAG"),
    ("Connector.kicad_sym", "USB_B_Micro"),
    ("Connector_Generic.kicad_sym", "Conn_01x02"),
    ("Connector_Generic.kicad_sym", "Conn_01x04"),
    ("Switch.kicad_sym", "SW_Push"),
]

def main():
    PROJECT.mkdir(parents=True, exist_ok=True)
    (PROJECT / "docs").mkdir(exist_ok=True)
    (PROJECT / "production").mkdir(exist_ok=True)

    print("Embedding symbols...")
    lib_chunks = []
    pin_db = {}
    for lib, name in SPECS:
        block, lib_id = embed_symbol(lib, name)
        lib_chunks.append(block)
        pins = []
        idx = 0
        while True:
            m = re.search(r'\(pin (\w+) (\w+)', block[idx:])
            if not m:
                break
            start = idx + m.start()
            ptype, shape = m.group(1), m.group(2)
            d = 0
            j = start
            pb = None
            while j < len(block):
                c = block[j]
                if c == '"':
                    j += 1
                    while j < len(block):
                        if block[j] == '\\':
                            j += 2
                            continue
                        if block[j] == '"':
                            j += 1
                            break
                        j += 1
                    continue
                if c == '(':
                    d += 1
                elif c == ')':
                    d -= 1
                    if d == 0:
                        pb = block[start:j+1]
                        break
                j += 1
            if not pb:
                break
            at = re.search(r'\(at ([-\d.]+) ([-\d.]+) ([-\d.]+)\)', pb)
            name = re.search(r'\(name "([^"]*)"', pb)
            num = re.search(r'\(number "([^"]*)"', pb)
            if at and name and num:
                # skip multi-number power pins like [1,15,38,39] for individual connect - handle as GND
                pnum = num.group(1)
                pins.append((pnum, name.group(1), ptype, float(at.group(1)), float(at.group(2)), float(at.group(3))))
            idx = j + 1
        pin_db[lib_id] = pins
        print(f"  {lib_id}: {len(pins)} pins")
    lib_symbols = "\n".join(lib_chunks)

    def component(lib_id, ref, value, footprint, x, y, extra=None, rot=0):
        extras = ""
        if extra:
            for k, v in extra.items():
                extras += f'''
\t\t(property "{k}" "{v}"
\t\t\t(at {x} {y} {int(rot)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t)'''
        return f'''\t(symbol
\t\t(lib_id "{lib_id}")
\t\t(at {x} {y} {int(rot)})
\t\t(unit 1)
\t\t(exclude_from_sim no)
\t\t(in_bom yes)
\t\t(on_board yes)
\t\t(dnp no)
\t\t(uuid "{uid()}")
\t\t(property "Reference" "{ref}"
\t\t\t(at {x} {y + 2.54} {int(rot)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t)
\t\t)
\t\t(property "Value" "{value}"
\t\t\t(at {x} {y - 2.54} {int(rot)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t)
\t\t)
\t\t(property "Footprint" "{footprint}"
\t\t\t(at {x} {y} {int(rot)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t)
\t\t(property "Datasheet" "~"
\t\t\t(at {x} {y} {int(rot)})
\t\t\t(effects
\t\t\t\t(font
\t\t\t\t\t(size 1.27 1.27)
\t\t\t\t)
\t\t\t\t(hide yes)
\t\t\t)
\t\t){extras}
\t\t(instances
\t\t\t(project "AeroFC"
\t\t\t\t(path "/{SHEET}"
\t\t\t\t\t(reference "{ref}")
\t\t\t\t\t(unit 1)
\t\t\t\t)
\t\t\t)
\t\t)
\t)'''

    def glabel(name, x, y, rot=0, shape="bidirectional"):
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

    def wire(x1, y1, x2, y2):
        return f'''\t(wire
\t\t(pts
\t\t\t(xy {x1} {y1}) (xy {x2} {y2})
\t\t)
\t\t(stroke
\t\t\t(width 0)
\t\t\t(type default)
\t\t)
\t\t(uuid "{uid()}")
\t)'''

    def no_connect(x, y):
        return f'''\t(no_connect
\t\t(at {x} {y})
\t\t(uuid "{uid()}")
\t)'''

    def text(t, x, y, size=2.0):
        return f'''\t(text "{t}"
\t\t(exclude_from_sim no)
\t\t(at {x} {y} 0)
\t\t(effects
\t\t\t(font
\t\t\t\t(size {size} {size})
\t\t\t\t(bold yes)
\t\t\t)
\t\t\t(justify left bottom)
\t\t)
\t\t(uuid "{uid()}")
\t)'''

    parts, labels, wires, ncs = [], [], [], []
    parts += [
        text("AeroFC-1S  |  1S Brushed Micro-Quad Flight Controller  |  Rev A", 20, 12, 2.5),
        text("BLOCK A: POWER INPUT + 3.3V LDO", 20, 22, 1.8),
        text("BLOCK B: ESP32-WROOM-32E MCU", 20, 90, 1.8),
        text("BLOCK C: MPU-6050 + BMP280 SENSORS", 200, 22, 1.8),
        text("BLOCK D: USB-UART CH340C", 200, 95, 1.8),
        text("BLOCK E: 4x AO3400A MOTOR DRIVERS", 20, 170, 1.8),
    ]

    registry = []
    def add(lib_id, ref, value, fp, x, y, extra=None, rot=0):
        parts.append(component(lib_id, ref, value, fp, x, y, extra, rot))
        registry.append((ref, lib_id, x, y, rot))

    add("Connector_Generic:Conn_01x02", "J2", "BAT_1S", "Connector_JST:JST_PH_B2B-PH-K_1x02_P2.00mm_Vertical", 40, 40, {"LCSC": "C158012"})
    add("Device:Fuse", "F1", "3A_PTC", "Fuse:Fuse_1206_3216Metric", 60, 40, {"LCSC": "C70012"})
    add("Regulator_Linear:AP2112K-3.3", "U4", "AP2112K-3.3", "Package_TO_SOT_SMD:SOT-23-5", 95, 50, {"LCSC": "C51118", "MPN": "AP2112K-3.3TRG1"})
    add("Device:C", "C1", "10uF", "Capacitor_SMD:C_0805_2012Metric", 80, 35, {"LCSC": "C15850"})
    add("Device:C", "C2", "10uF", "Capacitor_SMD:C_0805_2012Metric", 115, 35, {"LCSC": "C15850"})
    add("Device:C", "C3", "100nF", "Capacitor_SMD:C_0603_1608Metric", 115, 50, {"LCSC": "C14663"})
    add("Device:C", "C4", "100nF", "Capacitor_SMD:C_0603_1608Metric", 80, 60, {"LCSC": "C14663"})
    add("Device:R", "R1", "10k", "Resistor_SMD:R_0603_1608Metric", 140, 40, {"LCSC": "C25804"})
    add("Device:R", "R2", "22k", "Resistor_SMD:R_0603_1608Metric", 140, 55, {"LCSC": "C25809"})
    add("Device:C", "C5", "100nF", "Capacitor_SMD:C_0603_1608Metric", 155, 55, {"LCSC": "C14663"})
    add("Device:R", "R3", "10k", "Resistor_SMD:R_0603_1608Metric", 95, 30, {"LCSC": "C25804"})
    add("power:GND", "#PWR01", "GND", "", 50, 70)
    add("power:GND", "#PWR02", "GND", "", 95, 70)
    add("power:+3V3", "#PWR03", "+3V3", "", 115, 20)
    add("power:PWR_FLAG", "#FLG01", "PWR_FLAG", "", 125, 20)
    add("power:PWR_FLAG", "#FLG02", "PWR_FLAG", "", 70, 30)
    add("RF_Module:ESP32-WROOM-32E", "U1", "ESP32-WROOM-32E-N4", "RF_Module:ESP32-WROOM-32E", 70, 125, {"LCSC": "C2913202", "MPN": "ESP32-WROOM-32E-N4"})
    add("Device:C", "C6", "10uF", "Capacitor_SMD:C_0805_2012Metric", 40, 110, {"LCSC": "C15850"})
    add("Device:C", "C7", "100nF", "Capacitor_SMD:C_0603_1608Metric", 40, 120, {"LCSC": "C14663"})
    add("Device:R", "R4", "10k", "Resistor_SMD:R_0603_1608Metric", 40, 135, {"LCSC": "C25804"})
    add("Device:C", "C8", "1uF", "Capacitor_SMD:C_0603_1608Metric", 40, 145, {"LCSC": "C15849"})
    add("Device:R", "R5", "10k", "Resistor_SMD:R_0603_1608Metric", 110, 130, {"LCSC": "C25804"})
    add("Switch:SW_Push", "SW1", "BOOT", "Button_Switch_SMD:SW_SPST_B3U-1000P", 110, 145, {"LCSC": "C318884"})
    add("Device:LED", "LED1", "GREEN", "LED_SMD:LED_0603_1608Metric", 130, 115, {"LCSC": "C72043"})
    add("Device:R", "R6", "1k", "Resistor_SMD:R_0603_1608Metric", 130, 125, {"LCSC": "C21190"})
    add("Device:LED", "LED2", "RED", "LED_SMD:LED_0603_1608Metric", 145, 115, {"LCSC": "C2286"})
    add("Device:R", "R7", "1k", "Resistor_SMD:R_0603_1608Metric", 145, 125, {"LCSC": "C21190"})
    add("Device:R", "R8", "4.7k", "Resistor_SMD:R_0603_1608Metric", 165, 145, {"LCSC": "C23162"})
    add("Device:R", "R9", "4.7k", "Resistor_SMD:R_0603_1608Metric", 165, 155, {"LCSC": "C23162"})
    add("Sensor_Motion:MPU-6050", "U2", "MPU-6050", "Sensor_Motion:InvenSense_QFN-24_4x4mm_P0.5mm", 230, 50, {"LCSC": "C24112"})
    add("Sensor_Pressure:BMP280", "U3", "BMP280", "Package_LGA:Bosch_LGA-8_2x2.5mm_P0.65mm_ClockwisePinNumbering", 280, 50, {"LCSC": "C83260"})
    add("Device:C", "C9", "100nF", "Capacitor_SMD:C_0603_1608Metric", 215, 35, {"LCSC": "C14663"})
    add("Device:C", "C10", "10nF", "Capacitor_SMD:C_0603_1608Metric", 215, 50, {"LCSC": "C14995"})
    add("Device:C", "C11", "100nF", "Capacitor_SMD:C_0603_1608Metric", 265, 35, {"LCSC": "C14663"})
    add("Device:C", "C12", "100nF", "Capacitor_SMD:C_0603_1608Metric", 295, 35, {"LCSC": "C14663"})
    add("Interface_USB:CH340C", "U5", "CH340C", "Package_SO:SOIC-16_3.9x9.9mm_P1.27mm", 250, 125, {"LCSC": "C84681"})
    add("Connector:USB_B_Micro", "J1", "USB_Micro_B", "Connector_USB:USB_Micro-B_Molex-105017-0001", 200, 125, {"LCSC": "C165948"})
    add("Device:C", "C13", "100nF", "Capacitor_SMD:C_0603_1608Metric", 270, 110, {"LCSC": "C14663"})
    add("Device:C", "C14", "100nF", "Capacitor_SMD:C_0603_1608Metric", 270, 140, {"LCSC": "C14663"})
    add("Device:R", "R10", "0R", "Resistor_SMD:R_0603_1608Metric", 220, 140, {"LCSC": "C21189"})
    add("Device:R", "R11", "0R", "Resistor_SMD:R_0603_1608Metric", 220, 150, {"LCSC": "C21189"})
    for i in range(4):
        x, y = 45 + i * 55, 195
        add("Transistor_FET:AO3400A", f"Q{i+1}", "AO3400A", "Package_TO_SOT_SMD:SOT-23", x, y, {"LCSC": "C20917"})
        add("Diode:SS34", f"D{i+1}", "SS14", "Diode_SMD:D_SMA", x + 20, y, {"LCSC": "C115147", "MPN": "SS14"})
        add("Connector_Generic:Conn_01x02", f"J{i+3}", f"M{i+1}", "Connector_PinHeader_2.54mm:PinHeader_1x02_P2.54mm_Vertical", x + 10, y + 20)
        add("Device:R", f"R{12+i}", "100R", "Resistor_SMD:R_0603_1608Metric", x - 15, y, {"LCSC": "C22775"})
    add("Connector_Generic:Conn_01x04", "J7", "EXP_I2C", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical", 310, 125)

    NET_BY_REF_NUM = {
        "J2": {"1": "VBAT_IN", "2": "GND"}, "F1": {"1": "VBAT_IN", "2": "VBAT"},
        "U4": {"1": "VBAT", "2": "GND", "3": "VBAT", "5": "+3V3"},
        "C1": {"1": "VBAT", "2": "GND"}, "C2": {"1": "+3V3", "2": "GND"}, "C3": {"1": "+3V3", "2": "GND"}, "C4": {"1": "VBAT", "2": "GND"},
        "R1": {"1": "VBAT", "2": "VBAT_SENSE"}, "R2": {"1": "VBAT_SENSE", "2": "GND"}, "C5": {"1": "VBAT_SENSE", "2": "GND"},
        "R3": {"1": "VBAT", "2": "VBAT"},
        "#PWR01": {"1": "GND"}, "#PWR02": {"1": "GND"}, "#PWR03": {"1": "+3V3"}, "#FLG01": {"1": "+3V3"}, "#FLG02": {"1": "VBAT"},
        "C6": {"1": "+3V3", "2": "GND"}, "C7": {"1": "+3V3", "2": "GND"}, "R4": {"1": "+3V3", "2": "ESP_EN"}, "C8": {"1": "ESP_EN", "2": "GND"},
        "R5": {"1": "+3V3", "2": "GPIO0"}, "SW1": {"1": "GPIO0", "2": "GND"},
        "R6": {"1": "+3V3", "2": "LED_STATUS"}, "LED1": {"1": "GND", "2": "LED_STATUS"},
        "R7": {"1": "+3V3", "2": "LED_ARMED"}, "LED2": {"1": "GND", "2": "LED_ARMED"},
        "R8": {"1": "+3V3", "2": "I2C_SDA"}, "R9": {"1": "+3V3", "2": "I2C_SCL"},
        "C9": {"1": "+3V3", "2": "GND"}, "C10": {"1": "MPU_REGOUT", "2": "GND"}, "C11": {"1": "+3V3", "2": "GND"}, "C12": {"1": "+3V3", "2": "GND"},
        "C13": {"1": "+3V3", "2": "GND"}, "C14": {"1": "CH340_V3", "2": "GND"},
        "R10": {"1": "USB_DP", "2": "USB_DP"}, "R11": {"1": "USB_DM", "2": "USB_DM"},
        "J7": {"1": "+3V3", "2": "GND", "3": "I2C_SDA", "4": "I2C_SCL"},
    }
    for i in range(1, 5):
        NET_BY_REF_NUM[f"R{11+i}"] = {"1": f"MOT{i}_PWM", "2": f"MOT{i}_GATE"}
        NET_BY_REF_NUM[f"Q{i}"] = {"1": f"MOT{i}_GATE", "2": "GND", "3": f"MOT{i}"}
        NET_BY_REF_NUM[f"D{i}"] = {"1": f"MOT{i}", "2": "VBAT"}
        NET_BY_REF_NUM[f"J{i+2}"] = {"1": f"MOT{i}", "2": "VBAT"}

    NAME_MAPS = {
        "U1": {"GND": "GND", "VDD": "+3V3", "EN": "ESP_EN", "IO0": "GPIO0", "IO16": "MOT1_PWM", "IO17": "MOT2_PWM", "IO18": "MOT3_PWM", "IO19": "MOT4_PWM", "IO21": "I2C_SDA", "IO22": "I2C_SCL", "IO2": "LED_STATUS", "IO4": "LED_ARMED", "SENSOR_VP": "VBAT_SENSE", "TXD0": "UART_TXD", "RXD0": "UART_RXD", "U0TXD": "UART_TXD", "U0RXD": "UART_RXD"},
        "U2": {"VDD": "+3V3", "VLOGIC": "+3V3", "GND": "GND", "RESV_GND": "GND", "SDA": "I2C_SDA", "SCL": "I2C_SCL", "AD0": "GND", "nCS": "+3V3", "FSYNC": "GND", "CLKIN": "GND", "REGOUT": "MPU_REGOUT", "CPOUT": "GND", "INT": None},
        "U3": {"VDD": "+3V3", "VDDIO": "+3V3", "GND": "GND", "SDI": "I2C_SDA", "SCK": "I2C_SCL", "CSB": "+3V3", "SDO": "GND"},
        "U5": {"GND": "GND", "VCC": "+3V3", "V3": "CH340_V3", "TXD": "UART_RXD", "RXD": "UART_TXD", "UD+": "USB_DP", "UD-": "USB_DM", "RTS": None, "DTR": None, "CTS": None, "DCD": None, "RI": None, "DSR": None, "R232": None},
        "J1": {"VBUS": None, "D-": "USB_DM", "D+": "USB_DP", "ID": None, "GND": "GND", "Shield": "GND"},
    }

    for ref, lib_id, x, y, rot in registry:
        pins = pin_db.get(lib_id, [])
        rad = math.radians(rot)
        cos_r, sin_r = math.cos(rad), math.sin(rad)
        num_map = NET_BY_REF_NUM.get(ref, {})
        name_map = NAME_MAPS.get(ref, {})
        for pnum, pname, ptype, lx, ly, lrot in pins:
            # KiCad schematic: Y grows up for placement, but pin local Y is applied inverted
            # abs = place + R*(lx, -ly) effectively for rot=0: (x+lx, y-ly)
            ax = x + (lx * cos_r - (-ly) * sin_r)
            ay = y + (lx * sin_r + (-ly) * cos_r)
            net = num_map.get(pnum)
            if net is None and name_map:
                net = name_map.get(pname) if pname in name_map else name_map.get(pname.split("/")[0])
            if net is None and pname == "GND":
                net = "GND"
            if net is None and pname in ("VDD", "3V3") and ref == "U1":
                net = "+3V3"
            if ref == "U4" and pnum == "4":
                net = None
            if pname.upper() in ("NC", "N.C.", "N/C"):
                net = None
            if net is None:
                ncs.append(no_connect(ax, ay))
            else:
                shape = "passive" if net in ("GND", "+3V3", "VBAT", "VBAT_IN", "MOT1", "MOT2", "MOT3", "MOT4", "MPU_REGOUT", "CH340_V3") else "bidirectional"
                lx2 = ax - 2.54
                wires.append(wire(ax, ay, lx2, ay))
                labels.append(glabel(net, lx2, ay, 180, shape))

    sch = f'''(kicad_sch
\t(version 20250114)
\t(generator "eeschema")
\t(generator_version "9.0")
\t(uuid "{SHEET}")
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
{chr(10).join(parts)}
{chr(10).join(wires)}
{chr(10).join(labels)}
{chr(10).join(ncs)}
\t(sheet_instances
\t\t(path "/"
\t\t\t(page "1")
\t\t)
\t)
\t(embedded_fonts no)
)
'''
    (PROJECT / "AeroFC.kicad_sch").write_text(sch)
    print("SCH written", len(sch))

    # --- PCB (reuse raw footprints) ---
    def load_fp_raw(lib, name):
        path = FP_DIR / f"{lib}.pretty" / f"{name}.kicad_mod"
        if not path.exists():
            matches = list((FP_DIR / f"{lib}.pretty").glob(f"*{name}*"))
            path = matches[0]
        return path.read_text(encoding="utf-8")

    placements = [
        ("J1", 8, 8, 0, "Connector_USB", "USB_Micro-B_Molex-105017-0001", "USB_Micro_B"),
        ("U5", 22, 12, 0, "Package_SO", "SOIC-16_3.9x9.9mm_P1.27mm", "CH340C"),
        ("C13", 30, 6, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("C14", 30, 18, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("R10", 14, 16, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
        ("R11", 14, 20, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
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
        ("U2", 58, 32, 0, "Sensor_Motion", "InvenSense_QFN-24_4x4mm_P0.5mm", "MPU-6050"),
        ("U3", 58, 40, 0, "Package_LGA", "Bosch_LGA-8_2x2.5mm_P0.65mm_ClockwisePinNumbering", "BMP280"),
        ("C9", 64, 30, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("C10", 64, 34, 0, "Capacitor_SMD", "C_0603_1608Metric", "10nF"),
        ("C11", 64, 38, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
        ("C12", 64, 42, 0, "Capacitor_SMD", "C_0603_1608Metric", "100nF"),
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
        ("R20", 25, 36, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
        ("R21", 28, 36, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
        ("R22", 31, 36, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
        ("R23", 34, 36, 0, "Resistor_SMD", "R_0603_1608Metric", "0R"),
    ]

    fp_blocks = []
    for ref, x, y, rot, lib, name, value in placements:
        raw = load_fp_raw(lib, name)
        raw = re.sub(r'^\(footprint "[^"]*"', f'(footprint "{lib}:{name}"', raw, count=1)
        raw = re.sub(r'\(layer "[^"]*"\)', '(layer "F.Cu")', raw, count=1)
        raw = re.sub(r'\(at [-\d.]+ [-\d.]+(?: [-\d.]+)?\)', f'(at {x} {y} {rot})', raw, count=1)
        raw = re.sub(r'\(uuid "[^"]*"\)', f'(uuid "{uid()}")', raw, count=1)
        raw = re.sub(r'\(property "Reference" "[^"]*"', f'(property "Reference" "{ref}"', raw, count=1)
        raw = re.sub(r'\(property "Value" "[^"]*"', f'(property "Value" "{value}"', raw, count=1)
        if "(path " in raw:
            raw = re.sub(r'\(path "[^"]*"\)', f'(path "/{SHEET}/{uid()}")', raw, count=1)
        fp_blocks.append(raw)

    nets = [(0, ""), (1, "GND"), (2, "+3V3"), (3, "VBAT"), (4, "VBAT_IN"), (5, "VBAT_SENSE"),
            (6, "I2C_SDA"), (7, "I2C_SCL"), (8, "UART_TXD"), (9, "UART_RXD"),
            (10, "USB_DP"), (11, "USB_DM"), (12, "MOT1"), (13, "MOT2"), (14, "MOT3"), (15, "MOT4"),
            (16, "MOT1_PWM"), (17, "MOT2_PWM"), (18, "MOT3_PWM"), (19, "MOT4_PWM"),
            (20, "ESP_EN"), (21, "GPIO0"), (22, "LED_STATUS"), (23, "LED_ARMED")]
    net_txt = "\n".join(f'\t(net {i} "{n}")' for i, n in nets)
    tracks = []
    def add_track(net, w, pts):
        for i in range(len(pts) - 1):
            x1, y1 = pts[i]
            x2, y2 = pts[i + 1]
            tracks.append(f'''\t(segment
\t\t(start {x1} {y1})
\t\t(end {x2} {y2})
\t\t(width {w})
\t\t(layer "F.Cu")
\t\t(net {net})
\t\t(uuid "{uid()}")
\t)''')
    add_track(3, 1.0, [(40, 7), (55, 7), (55, 10)])
    add_track(3, 1.0, [(55, 14), (55, 46), (12, 46), (12, 48)])
    add_track(3, 1.0, [(30, 46), (30, 48)])
    add_track(3, 1.0, [(48, 46), (48, 48)])
    add_track(3, 1.0, [(64, 46), (64, 48)])
    add_track(2, 0.5, [(58, 12), (58, 20), (30, 20), (30, 24)])
    add_track(2, 0.4, [(58, 20), (58, 38)])
    add_track(1, 0.8, [(40, 9), (40, 50), (12, 50)])
    add_track(6, 0.25, [(42, 35), (56, 35), (56, 32)])
    add_track(7, 0.25, [(42, 37), (56, 37), (56, 34)])
    add_track(16, 0.25, [(28, 38), (28, 45), (10, 45), (10, 48)])
    add_track(17, 0.25, [(30, 38), (30, 45)])
    add_track(18, 0.25, [(32, 38), (32, 45), (46, 45), (46, 48)])
    add_track(19, 0.25, [(34, 38), (34, 45), (62, 45), (62, 48)])
    add_track(8, 0.25, [(28, 26), (28, 16), (24, 16)])
    add_track(9, 0.25, [(26, 26), (26, 18), (24, 18)])
    add_track(10, 0.25, [(12, 10), (14, 16)])
    add_track(11, 0.25, [(12, 12), (14, 20)])

    w, h = 70.0, 55.0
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
\t\t(rev "A")
\t\t(company "Project Drone")
\t)
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(31 "B.Cu" signal hide)
\t\t(32 "B.Adhes" user "B.Adhesive")
\t\t(33 "F.Adhes" user "F.Adhesive")
\t\t(34 "B.Paste" user)
\t\t(35 "F.Paste" user)
\t\t(36 "B.SilkS" user "B.Silkscreen")
\t\t(37 "F.SilkS" user "F.Silkscreen")
\t\t(38 "B.Mask" user)
\t\t(39 "F.Mask" user)
\t\t(40 "Dwgs.User" user "User.Drawings")
\t\t(41 "Cmts.User" user "User.Comments")
\t\t(42 "Eco1.User" user "User.Eco1")
\t\t(43 "Eco2.User" user "User.Eco2")
\t\t(44 "Edge.Cuts" user)
\t\t(45 "Margin" user)
\t\t(46 "B.CrtYd" user "B.Courtyard")
\t\t(47 "F.CrtYd" user "F.Courtyard")
\t\t(48 "B.Fab" user)
\t\t(49 "F.Fab" user)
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
\t\t\t(outputdirectory "production/")
\t\t)
\t)
{net_txt}
\t(gr_rect
\t\t(start 0 0)
\t\t(end {w} {h})
\t\t(stroke
\t\t\t(width 0.1)
\t\t\t(type default)
\t\t)
\t\t(fill no)
\t\t(layer "Edge.Cuts")
\t\t(uuid "{uid()}")
\t)
\t(gr_text "AeroFC-1S"
\t\t(at 35 2 0)
\t\t(layer "F.SilkS")
\t\t(uuid "{uid()}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 1.5 1.5)
\t\t\t\t(thickness 0.2)
\t\t\t)
\t\t\t(justify center bottom)
\t\t)
\t)
\t(gr_text "SINGLE-SIDED F.Cu | 1S BRUSHED MICRO-QUAD FC | REV A"
\t\t(at 35 54.2 0)
\t\t(layer "F.SilkS")
\t\t(uuid "{uid()}")
\t\t(effects
\t\t\t(font
\t\t\t\t(size 0.7 0.7)
\t\t\t\t(thickness 0.1)
\t\t\t)
\t\t\t(justify center)
\t\t)
\t)
{chr(10).join(fp_blocks)}
{chr(10).join(tracks)}
\t(zone
\t\t(net 1)
\t\t(net_name "GND")
\t\t(layer "F.Cu")
\t\t(uuid "{uid()}")
\t\t(hatch edge 0.5)
\t\t(connect_pads
\t\t\t(clearance 0.3)
\t\t)
\t\t(min_thickness 0.25)
\t\t(filled_areas_thickness no)
\t\t(fill yes
\t\t\t(thermal_gap 0.5)
\t\t\t(thermal_bridge_width 0.5)
\t\t)
\t\t(polygon
\t\t\t(pts
\t\t\t\t(xy 0.8 0.8)
\t\t\t\t(xy {w - 0.8} 0.8)
\t\t\t\t(xy {w - 0.8} {h - 0.8})
\t\t\t\t(xy 0.8 {h - 0.8})
\t\t\t)
\t\t)
\t)
\t(embedded_fonts no)
)
'''
    (PROJECT / "AeroFC.kicad_pcb").write_text(pcb)
    print("PCB written", len(pcb), "footprints", len(fp_blocks))

    # tables
    (PROJECT / "sym-lib-table").write_text("(sym_lib_table\n  (version 7)\n)\n")
    (PROJECT / "fp-lib-table").write_text("(fp_lib_table\n  (version 7)\n)\n")

    # ERC
    r = subprocess.run([KICAD, "sch", "erc", str(PROJECT / "AeroFC.kicad_sch"),
                        "-o", str(PROJECT / "docs/erc_report.txt"),
                        "--format", "report", "--severity-all"], capture_output=True, text=True)
    print("ERC stderr:", (r.stderr or "")[:200])
    if (PROJECT / "docs/erc_report.txt").exists():
        erc = (PROJECT / "docs/erc_report.txt").read_text()
        print(erc[:3000])
        print("=== counts: errors", erc.count("; error"), "warnings", erc.count("; warning"))
    else:
        print("NO ERC REPORT")

    # DRC
    r2 = subprocess.run([KICAD, "pcb", "drc", str(PROJECT / "AeroFC.kicad_pcb"),
                         "-o", str(PROJECT / "docs/drc_report.txt"),
                         "--format", "report", "--severity-all"], capture_output=True, text=True)
    print("DRC stderr:", (r2.stderr or "")[:200])
    if (PROJECT / "docs/drc_report.txt").exists():
        drc = (PROJECT / "docs/drc_report.txt").read_text()
        print(drc[:2000])
        print("=== DRC errors", drc.count("; error"), "warnings", drc.count("; warning"))
    else:
        print("NO DRC REPORT")

if __name__ == "__main__":
    main()
