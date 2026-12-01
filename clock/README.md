# Clock runs

How fast or slow does the board's clock run, and how does that change with
temperature? The clock-log firmware (`firmware/clocklog`) prints the GRTC
count and the die temperature at every wake. `clocklog.py` stamps each
line with the PC's time; `clockfit.py` fits the rate.

## Running a clock run

```
cd clock
py -3 -m venv .venv
.venv\Scripts\python -m pip install -e .[test]

..\scripts\build.ps1 -App clocklog -Clock rc      # or -Clock xtal
..\scripts\flash.ps1 -App clocklog -Clock rc
# unplug the debug probe: with a probe attached, System OFF is only emulated
.venv\Scripts\python clocklog.py COM5             # Ctrl+C to stop
.venv\Scripts\python clockfit.py ..\runs\local\clock-<time>.csv --plot fit.png
```

The logger keeps going if the cable is pulled and comes back. Each run is
one CSV under `runs/local/` (not committed). Several runs can be fitted
together; each is fitted on its own, and the plot overlays them.

With no board, `clocklog.py --sim 37.5 --period 10` runs a fake board
whose clock is 37.5 ppm fast against the PC, through the same code path.

## The two builds

- **Crystal** (`-Clock xtal`): the GRTC runs from the LFXO. The firmware
  sleeps in System OFF between wakes and the GRTC wakes it, as the logger
  will. Each wake is a reset (cause 800, `RESET_CLOCK`).
- **RC** (`-Clock rc`): the GRTC runs from LFLPRC, which stops in System
  OFF, so the firmware idles in System ON instead.

Wakes fall on whole multiples of the period (default 60 s,
`CONFIG_CW_CLOCKLOG_PERIOD_S`) in the GRTC count, so a late wake does not
push the later ones.

## Lines from the board

```
#CWCLK v=1 hz=1000000 src=lfxo sleep=off period=60 board=ophelia4ev/nrf54l15/cpuapp
CWCLK,<GRTC count>,<die temperature in milli-degrees C>,<reset cause, hex>
```

The header comes after any boot that is not a GRTC wake. The reset cause
is Zephyr's hwinfo bit set for the boot before the line, and 0 on later
lines of the same boot. The temperature is empty if it could not be read.

## How true time is kept

Windows does not keep the PC clock right on its own: on the PC used here
the Windows Time service was stopped, and the clock was 1.3 s off at the
start of session 8. Even when it runs, it syncs about once a week by
default and may step the clock. So the logger does not use the PC's wall
clock at all:

- Every line is stamped with the PC's monotonic clock
  (`time.perf_counter_ns`, the Windows performance counter), which is
  never stepped.
- Every 64 seconds the logger asks an NTP server for the time (plain
  SNTP), and stamps the exchange with the same monotonic clock.
- The fit keeps the quicker half of the NTP exchanges, fits a straight
  line from the monotonic clock to NTP time, and so learns the PC
  clock's own rate error. That error is taken out of the board's figure.

Without NTP (`--ntp off` or `clockfit.py --no-ntp`) the PC's monotonic
clock is taken as true, and its error, often tens of ppm, stays in the
board's figure.

The stamp is taken when the line arrives, a few milliseconds after the
count was read: the UART time for the line, plus the USB serial
adapter's latency timer (16 ms by default for FTDI). The constant part
does not change the rate; the varying part shows as scatter and averages
out over hundreds of points. Setting the FTDI latency timer to 1 ms
(Device Manager, the port, Advanced) cuts the scatter.

## What the fit reports

The rate in ppm (positive: the board's clock runs fast) with its standard
error, the same as seconds a day, the scatter of the points about the
line, the PC clock's own rate against NTP, the die temperature range,
any resets in the run and, if the temperature spans 2 degrees or more,
the rate change per degree from hour-long windows. If the GRTC count goes
backwards, the run is split into segments with one shared rate.
