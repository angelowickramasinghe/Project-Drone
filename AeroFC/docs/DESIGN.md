# AeroFC-1S — Design Overview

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
