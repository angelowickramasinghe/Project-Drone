# AeroFC-1S — Electrical Calculations & Datasheet Checks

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
\[ V_{in,min} ≈ 3.3 + V_{drop}(I) \]
At I = 300 mA, dropout ~0.15–0.2 V → Vin min ≈ **3.5 V**.  
⇒ At 3.5 V pack the LDO is **at the edge**. Design choices:
1. Flight software brown-out at **3.55–3.60 V** measured on VBAT_SENSE.
2. Bulk 10 µF on IN/OUT (C1/C2) + 100 nF HF caps (C3/C4) per datasheet layout notes.

### Dissipation
\[ P_D = (V_{in} - 3.3)\cdot I_{load} \]
Worst continuous: (4.2 − 3.3)·0.35 ≈ **0.32 W**.  
SOT-23-5 θJA ~200–250 °C/W on minimal copper → ΔT ≈ 65–80 °C. Acceptable with solid copper pour on VIN/VOUT/GND (this layout ties LDO to VBAT/+3V3 pours).

**Verdict: AP2112K-3.3 is appropriate** for 1S logic up to ~500 mA with thermal copper.

---

## 3. VBAT ADC divider

ESP32 ADC input absolute max = 3.3 V (use ADC1, 11 dB atten for ~0–3.1 V full-scale usable).

\[ V_{ADC} = V_{BAT}\cdot \frac{R2}{R1+R2} = V_{BAT}\cdot \frac{22k}{10k+22k} = 0.6875\,V_{BAT} \]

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
\[ P = I^2 R_{DS} ≈ 1^2 \cdot 0.05 = 50\,mW \]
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
