# Firmware

nRF Connect SDK v3.4.2 application for the Proteus-IV board, built for
`ophelia4ev/nrf54l15/cpuapp`.

The application is still a copy of Zephyr's `samples/bluetooth/peripheral`
from `nrfconnect/sdk-zephyr` at tag `ncs-v3.4.2`, with the project and
device names changed. Those files keep their Apache-2.0 headers. The logger
replaces it.

## Board support

Zephyr has no Proteus-IV board, so `boards/ophelia4ev_nrf54l15_cpuapp.overlay`
adapts Würth's Ophelia-IV board files (same nRF54L15) to the Proteus-IV EV
board. West picks it up by itself for this board. It:

- removes the Ophelia-IV LEDs, PWM LED and buttons that sit on our pins or
  on pins this board does not wire, UART30 (its RX is our accelerometer
  interrupt on P0.01) and the external SPI flash;
- keeps LED_0 (yellow, P1.09) and LED_1 (blue, P1.11), the console on
  UART20 and NFC on P1.02 and P1.03;
- adds I2C on TWIM21 for the Würth Sensor FeatherWing: SCL on P1.08, SDA on
  P1.10 (SCL must be on one of the nRF54L15's dedicated clock pins);
- names the WSEN-ITDS interrupt pin P0.01 in `zephyr,user`;
- sets the LFXO load to 9 pF for the Würth 830009706 crystal;
- replaces the partition map: 384 KB app, 32 KB storage, 1108 KB log, no
  bootloader slots;
- declares 4 KB of retained RAM at the top of SRAM, which System OFF keeps.

`boards/ophelia4ev_nrf54l15_cpuapp.conf` makes the linker hold the image to
the app partition.

## Clock

Two config fragments choose the 32 kHz clock:

- `clock-xtal.conf` — the crystal at Q1 (LFXO). The GRTC keeps running in
  System OFF, so the minute wake from System OFF works. The default.
- `clock-rc.conf` — the internal RC. The GRTC then runs from LFLPRC, which
  stops in System OFF, so this build must idle in System ON. Used for the
  RC clock runs.

```
..\scripts\build.ps1              # crystal, into build-xtal
..\scripts\build.ps1 -Clock rc    # RC, into build-rc
..\scripts\flash.ps1 [-Clock rc]
```

CI builds both.

## Clock-log build

`clocklog/` is a second, small application for the clock runs: it wakes
on a fixed GRTC grid and prints the GRTC count and die temperature over the
console. It takes the same clock fragments, and its `boards/` folder
includes the overlay above, so both apps see the same board. See
`clock/README.md` for the PC side.

```
..\scripts\build.ps1 -App clocklog -Clock rc   # into build-clocklog-rc
..\scripts\flash.ps1 -App clocklog -Clock rc
```

CI builds it for both clocks too.
