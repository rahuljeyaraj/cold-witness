# Test vectors

Shared by every Cold-witness verifier: the Python one in `verifier/`, the
TypeScript one for the phone, and later the firmware's own tests. Each
implementation must give exactly what the JSON says.

Made by `verifier/make_vectors.py`. Do not edit by hand. The bytes are
reproducible: a fixed test key and deterministic signatures (RFC 6979).

## Files

- `NAME.cwlog` — a log file, FORMAT.md section 12.
- `NAME.json` — what a verifier must find in it:
  - `nonce`: the nonce the reader sent with `SIGN`, hex.
  - `key_id`: the key ID of the signing key.
  - `expected`: the verdict and the numbers. Seconds and degrees are
    rounded to three decimals; temperatures are in 0.01 °C except
    `mkt_c` and `t_avg` (0.01 °C, three decimals of that).
  - `link`, `link_valid`: the NFC link from the arrival tap, and whether
    its signature checks. The link carries the device's running summary,
    signed, not the verifier's verdict.

## The trips

| Name | Verdict | What it tests |
|------|---------|---------------|
| `clean` | PASS | Four days at 60 s in a fridge, strict rules, crystal at -12.7 ppm, one tap on the way. |
| `excursion` | FAIL | A 50-minute excursion to 11 °C breaks the 30-minute single limit; a 5-minute blip is under the 10-minute alarm delay and not counted. |
| `drop` | FAIL | In band throughout, but a drop with the drop rule on. |
| `reset_button` | PASS | The board's reset button is pressed; this assumes device time keeps running through a pin reset (not yet checked on the chip), so the press is an event, not a break. |
| `box_opened` | PASS | The trip button inside the box is pressed at hour 26: logged as `BUTTON`, so the reader sees the box was opened; the temperature rules still pass. |
| `power_loss` | INCOMPLETE | Power lost for 37 minutes; device time restarts, so the log has a time break. |
| `warm_seal` | PASS | Sealed at 21 °C, cools into the band in about an hour; passes only because it arms at the first in-band reading. RC clock at +310 ppm. |
| `no_arrival` | INCOMPLETE | Read out with no arrival anchor; times are uncorrected. |
| `hand` | FAIL | Eight readings, two excursions of 20 and 10 minutes against a 25-minute total limit. Checked by hand in `verifier/tests`. |
| `tampered_reading` | INVALID | `clean` with one reading raised by 1.00 °C after signing. |
| `tampered_truncated` | INVALID | `clean` with its last two records cut off. |
| `tampered_link` | link invalid | `clean`'s link with one character changed. |

## The test key

Public key ID `04cf75c68a6ab243`. Its private key is derived from a seed
in `verifier/coldwitness/sim.py`, so it is public. It is for tests only
and must never be put on a device.
