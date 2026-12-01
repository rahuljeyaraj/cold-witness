# Verifier

Checks a Cold-witness log and judges the trip, following
`docs/FORMAT.md`. It parses the seal record and the records, rebuilds the
hash chain, checks the device's P-256 signature, corrects the device clock
with the two phone time anchors, applies the trip's rules (arming, alarm
delay, single and total limits, drops), and gives the verdict: PASS, FAIL,
INCOMPLETE or INVALID. It reports time out of band, the longest excursion,
the peak, minimum, maximum, average and mean kinetic temperature, every
event, any stretch with no data, and the clock error for the trip.

The TypeScript port for the phone is in `ts/`. It agrees with this one on
every file in `vectors/`, and CI checks both.

## Set up

Python 3.10 or newer.

```
cd verifier
python -m venv .venv
.venv\Scripts\activate          # Linux and macOS: source .venv/bin/activate
pip install -e .[chart,test]
```

## Use

```
python -m coldwitness verify ..\vectors\excursion.cwlog --chart trip.png
python -m coldwitness verify LOG.cwlog --nonce <hex> --known-key <hex>
python -m coldwitness verify LOG.cwlog --json
python -m coldwitness link "https://...#cw1.M.S.P"
```

`--nonce` is the 16 bytes the reader sent with `SIGN`; the report says
whether the statement carries it, which shows it is fresh.
`--known-key` is a key ID the reader trusts, such as the one printed on the
logger's label. Exit code: 0 PASS, 1 FAIL, 2 INCOMPLETE, 3 INVALID.

## Test trips

`coldwitness/sim.py` plays the logger in software and `coldwitness/trips.py`
defines the trips, each with the verdict it is built for. They are signed
with a fixed software test key; the device's own key never leaves the chip.

```
python make_vectors.py      # writes ../vectors/
pytest
```

The tests check that each trip gets its verdict, that the clock error is
recovered, that the warm-sealed trip passes only because of its arming
rule, that any one-byte edit makes a log INVALID, and that a small trip
matches a calculation done by hand (written out in the test).

## Files

- `coldwitness/fmt.py` — byte layouts: record, seal, statement, link, log file.
- `coldwitness/verify.py` — integrity check and the judging rules.
- `coldwitness/report.py` — text report and the JSON summary in the vectors.
- `coldwitness/chart.py` — temperature chart (needs matplotlib).
- `coldwitness/sim.py`, `coldwitness/trips.py` — the test trips.
- `make_vectors.py` — writes the shared vectors.
