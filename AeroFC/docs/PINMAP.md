# AeroFC-1S Pin Map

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
