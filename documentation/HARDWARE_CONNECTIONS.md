# SmartLabExam Hardware Connections

## MFRC522 RFID → ESP32
| MFRC522 | ESP32 |
|---|---|
| SDA / SS | GPIO 5 |
| SCK | GPIO 18 |
| MOSI | GPIO 23 |
| MISO | GPIO 19 |
| RST | GPIO 4 |
| 3.3V | 3V3 |
| GND | GND |

## SSD1306 OLED (I2C) → ESP32
| OLED | ESP32 |
|---|---|
| SDA | GPIO 21 |
| SCL | GPIO 22 |
| VCC | 3.3V |
| GND | GND |

## Physical button
One button leg → GPIO 27; other leg → GND. Firmware uses internal pull-up, so no external pull-up resistor is required.

Use 3.3V for RFID and OLED logic/power. Verify module pin labels before wiring.
