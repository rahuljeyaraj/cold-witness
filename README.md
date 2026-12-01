# Cold-witness

A sealed cold-chain temperature logger built on one Würth Elektronik
Proteus-IV (nRF54L15) evaluation board. It keeps its own time, chains and
signs its own record, and is read by tapping a phone on the closed box.

**Status:** early build. The record format is written (`docs/FORMAT.md`)
and the verifier implements it twice, in Python and in TypeScript, both
tested on simulated trips that are kept as shared test vectors
(`vectors/`). The firmware folder holds the
board overlay and a copy of the Zephyr Bluetooth LE peripheral sample; the
logger firmware itself is not written yet.

## Layout

- `firmware/` — Zephyr / nRF Connect SDK application for the board.
- `verifier/` — the log verifier in Python, with the trip simulator that
  makes the test vectors; `verifier/ts/` is the same verifier in
  TypeScript for the phone.
- `clock/` — the PC logger and rate fit for the clock runs, with the
  clock-log firmware in `firmware/clocklog/`.
- `vectors/` — signed test logs and the verdict each must get, shared by
  every verifier.
- `web/` — notes on the phone receiver. See the licence note below.
- `docs/` — the record format (`docs/FORMAT.md`), wiring, board changes
  and results.
- `scripts/` — build, flash and bench helpers.

## Building the firmware

Toolchain: nRF Connect SDK v3.4.2 (Zephyr 4.4), installed with nRF Util:

```
nrfutil install sdk-manager
nrfutil sdk-manager install v3.4.2
```

Build target: `ophelia4ev/nrf54l15/cpuapp`. Zephyr has no Proteus-IV board,
so the firmware uses the Würth Ophelia-IV board (same nRF54L15) with an
overlay.

On Windows:

```
.\scripts\build.ps1
```

That runs `west build` (sysbuild) inside the v3.4.2 toolchain, for the
crystal clock by default (`-Clock rc` for the internal RC; see
`firmware/README.md`). The image is
`firmware/build-xtal/firmware/zephyr/zephyr.hex`; sysbuild adds
`merged.hex` only when there is more than one image. Every
push is also built by GitHub Actions in Nordic's `sdk-nrf-toolchain`
container, and the image is kept as a build artifact.

## Flashing

The board files have no pyOCD runner, so pyOCD (0.37 or newer, target
`nrf54l`) is called directly on the hex. Auto-unlock is off by default,
because an unlock is a full erase and wipes the device keys:

```
.\scripts\flash.ps1
```

## Phone receiver and licences

The phone receiver is a fork of Würth Elektronik's Bluetooth LE Terminal
app, whose source Würth publishes on GitHub. That app is under Würth's own
licence, not an open-source licence, and the fork stays under it.

Everything in this repository is our own work under the MIT licence
(`LICENSE`), kept apart from the forked code. The one exception is noted at
the top of each file copied from a Zephyr sample, which keeps its original
Apache-2.0 header.
