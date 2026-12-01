# Cold-witness record format, version 1

This is the contract between the logger firmware, the Python verifier and
the phone page. Each of them follows this file; if the code and this file
disagree, the code is wrong. A change to any layout here bumps the
version number.

Status: draft 3, 2026-12-01. No firmware writes it yet. The Python
verifier in `verifier/` implements it, and the test vectors in `vectors/`
are its first output. Draft 2 settled the judging edge cases found while
writing the verifier (section 10.3) and added the log file (section 12).
Draft 3 adds the trip button: the `BUTTON` event, and `NEW_TRIP` only
after a button press. No existing byte layout changed and no device has
been built, so the version stays 1.

Contents:

1. Conventions
2. The record
3. Event types
4. The seal record
5. The hash chain
6. The signed statement
7. The NFC link
8. The Bluetooth LE service
9. Trip states
10. How a log is judged
11. Device storage (informative)
12. The log file

---

## 1. Conventions

- All integers are little-endian. `u8` to `u64` are unsigned, `i16` is
  two's complement.
- `u48` is a 6-byte little-endian unsigned integer.
- Text fields are fixed length, UTF-8 (shipment ID: ASCII only), padded
  with zero bytes. A field that fills its whole length has no terminator.
- Reserved bytes and reserved bits are zero when written. A reader
  rejects a record whose reserved bytes are not zero.
- Temperatures are `i16` in hundredths of a degree Celsius (0.01 °C per
  step), which is the WSEN-TIDS native output. 0x8000 (-327.68 °C) means
  "no reading". Resolution is not accuracy: the sensor is ±0.25 °C
  typical.
- **Device time** is the nRF54L15 GRTC system counter, in microseconds,
  as returned by `z_nrf_grtc_timer_read()`. It is counted from the 32 kHz
  clock (crystal or RC, see the seal record), keeps counting through
  System OFF, and is cleared by a power-on or brown-out reset. It is not
  wall-clock time; section 10.2 maps it to real time.
- **Phone time** is Unix time in milliseconds (UTC), as given by the
  phone at sealing and at arrival.
- `SHA-256` is FIPS 180-4. `||` is byte concatenation.
- The signature is ECDSA on P-256 (secp256r1) with SHA-256, written as
  raw `r || s`, 64 bytes, each half big-endian and zero-padded to 32
  bytes. This is what `psa_sign_hash` outputs and what WebCrypto
  verifies. (Python's `cryptography` wants DER: wrap with
  `encode_dss_signature`.)
- The public key is the 65-byte uncompressed SEC1 point `04 || X || Y`.
- **Key ID** is the first 8 bytes of SHA-256 of the 65-byte public key.
- **Device ID** is the nRF54L15 FICR device ID, 8 bytes, as returned by
  `hwinfo_get_device_id()`.
- base64url is RFC 4648 section 5, without `=` padding.

## 2. The record

Every log entry after the seal record is exactly 16 bytes, one RRAM word
line.

| Offset | Size | Type | Field  | Meaning |
|-------:|-----:|------|--------|---------|
| 0      | 3    | u24  | `seq`  | Position in the chain, 1 for the first record after the seal. Never 0. 0xFFFFFF means an empty slot. |
| 3      | 1    | u8   | `type` | Event type, section 3. |
| 4      | 6    | u48  | `t`    | Device time when the event happened, microseconds. |
| 10     | 6    | -    | `data` | Depends on `type`, section 3. |

`u48` microseconds runs 8.9 years before it wraps. The GRTC itself has 52
bits; the top 4 are dropped.

Record `n` always has `seq = n`. A reader rejects a log in which they
differ.

## 3. Event types

Unused bytes of `data` are reserved (zero).

| Code | Name      | When it is written | `data` |
|-----:|-----------|--------------------|--------|
| 0x01 | `READING` | At every sample wake. | `i16 temp`, `u8 status` (0 good, 1 sensor did not answer, 2 conversion out of range; `temp` is 0x8000 unless status is 0), 3 reserved. |
| 0x02 | `BOOT`    | At every boot that is not a wake from System OFF by the GRTC, the ITDS pin, the trip button or the NFC field: power-on, brown-out, reset pin, watchdog, lock-up, soft reset. A press of the board's reset button is therefore logged. | `u32 cause` (Zephyr `hwinfo` `RESET_*` bits as read at boot), `u16` reserved. |
| 0x03 | `DROP`    | When the WSEN-ITDS free-fall interrupt wakes the module. | `u8 ff_src` (ITDS free-fall source register as read), 5 reserved. |
| 0x04 | `TAP`     | When an NFC field wakes the module. | All reserved. |
| 0x05 | `CELL`    | Once a day, just after a sample wake, so it shows the cell under load. | `u16 millivolts`, 4 reserved. |
| 0x06 | `ARRIVE`  | When a phone sends the arrival anchor (section 8). | `u48 phone_ms`, the phone's Unix time in ms at the moment the device read `t`. |
| 0x07 | `FULL`    | Written once, in the last slot of the log partition, when it fills. No record follows it. | All reserved. |
| 0x08 | `BUTTON`  | When the trip button wakes the module or is pressed while it is awake. The button is inside the box, so a press means the box was open. | All reserved. |

Codes 0x09 to 0x7F are reserved for later versions. Codes 0x80 to 0xFF
are for bench and debug builds and must never appear in a sealed trip.

`u48 phone_ms` runs to the year 10889.

## 4. The seal record

The seal record is chain entry zero. It holds everything about the trip
that is fixed at sealing, so the rules a log is judged by cannot change
after the trip starts. It is 128 bytes.

The phone sends the fields marked P (section 8, `COMMISSION`). The device
fills the fields marked D.

| Offset | Size | Type | Src | Field | Meaning |
|-------:|-----:|------|:---:|-------|---------|
| 0   | 4  | -   | D | `magic` | ASCII `CWSL`. |
| 4   | 1  | u8  | D | `version` | 1. |
| 5   | 1  | u8  | D | `clock` | 32 kHz source: 0 internal RC (LFLPRC), 1 crystal (LFXO). |
| 6   | 2  | u16 | P | `period_s` | Seconds between sample wakes. 10 to 3600. |
| 8   | 8  | -   | D | `device_id` | Section 1. |
| 16  | 8  | -   | D | `key_id` | Section 1. |
| 24  | 8  | -   | D | `fw_build` | First 8 bytes of the firmware's git commit hash. |
| 32  | 4  | u32 | D | `fw_version` | `major << 16 \| minor << 8 \| patch`. |
| 36  | 4  | u32 | D | `capacity` | Number of 16-byte record slots in the log partition. |
| 40  | 8  | u64 | P | `seal_phone_ms` | Phone time at sealing. |
| 48  | 8  | u64 | D | `seal_t` | Device time when the device received `COMMISSION` (upper 16 bits zero). |
| 56  | 16 | -   | P | `shipment_id` | ASCII, zero-padded. |
| 72  | 32 | -   | P | `note` | UTF-8, zero-padded. |
| 104 | 2  | i16 | P | `band_low` | Lowest good temperature, 0.01 °C. |
| 106 | 2  | i16 | P | `band_high` | Highest good temperature, 0.01 °C. `band_low < band_high`. |
| 108 | 1  | u8  | P | `arm_mode` | 0 armed at sealing; 1 armed at the first reading inside the band; 2 armed `arm_delay_min` after sealing; 3 whichever of 1 and 2 comes first. |
| 109 | 1  | u8  | P | `drop_rule` | 0 drops are reported only; 1 any drop after arming fails the trip. |
| 110 | 2  | u16 | P | `arm_delay_min` | Minutes, for `arm_mode` 2 and 3. |
| 112 | 2  | u16 | P | `alarm_delay_min` | An excursion shorter than this is not counted. 0 counts every excursion. |
| 114 | 2  | u16 | P | `single_limit_min` | Fail if one counted excursion lasts longer than this. 0xFFFF means no single limit. |
| 116 | 2  | u16 | P | `total_limit_min` | Fail if all counted excursions together last longer than this. 0xFFFF means no total limit. |
| 118 | 1  | u8  | D | `ff_threshold` | ITDS free-fall threshold setting as written to the chip (FREE_FALL register FF_TH field). |
| 119 | 1  | u8  | D | `ff_duration` | ITDS free-fall duration setting, in samples at the ITDS data rate. |
| 120 | 8  | -   | - | reserved | Zero. |

The strictest rules, and the defaults the phone offers, are
`alarm_delay_min = 0`, `single_limit_min = 0`, `total_limit_min = 0xFFFF`:
any reading outside the band after arming fails the trip.

## 5. The hash chain

```
h0 = SHA-256(seal record, 128 bytes)
hn = SHA-256(h(n-1) || record n, 16 bytes)     for n = 1 .. N
```

`hN` is the chain head. It depends on the seal record and on every record
in order. Changing, removing, adding or reordering any byte changes `hN`.

`h0` also serves as the trip's identity: two trips never share it, because
the seal record holds the device ID, the seal time and `seal_t`.

The chain alone proves nothing; anyone can compute it. The signature over
the head (section 6) is what ties the record to this device's key.

## 6. The signed statement

The device signs a 160-byte statement `M`. It is the same layout for the
NFC tap and the Bluetooth read-out.

```
signature = ECDSA-P256-Sign(key, SHA-256(M))   (firmware: psa_sign_hash on SHA-256(M))
check     = ECDSA-P256-Verify(public key, M, signature)   (WebCrypto hashes M itself)
```

| Offset | Size | Type | Field | Meaning |
|-------:|-----:|------|-------|---------|
| 0   | 4  | -   | `magic` | ASCII `CWST`. |
| 4   | 1  | u8  | `version` | 1. |
| 5   | 1  | u8  | `kind` | 1 NFC tap, 2 Bluetooth read-out. |
| 6   | 1  | u8  | `verdict` | The device's own running view: 0 not sealed, 1 sealed but not armed yet, 2 pass so far, 3 fail. |
| 7   | 1  | u8  | `flags` | bit 0 arrival anchor present; bit 1 log full; bit 2 device time went backwards (power was lost); bit 3 a reading had no value; bit 4 a drop was logged. Other bits reserved. |
| 8   | 8  | -   | `device_id` | |
| 16  | 8  | -   | `key_id` | Must equal the key ID of the public key used to check. |
| 24  | 16 | -   | `shipment_id` | Copied from the seal record. |
| 40  | 32 | -   | `h0` | Hash of the seal record. All zero if not sealed. |
| 72  | 4  | u32 | `n` | Number of records after the seal. |
| 76  | 32 | -   | `head` | `hN`. Equal to `h0` when `n` is 0. |
| 108 | 8  | u64 | `t_sign` | Device time when `M` was made. |
| 116 | 16 | -   | `nonce` | From the phone for a read-out (section 8); zero for a tap. |
| 132 | 4  | u32 | `readings` | Number of `READING` records. |
| 136 | 4  | u32 | `elapsed_s` | `(t_sign - seal_t) / 1e6`, device time, not corrected. 0 if `t_sign < seal_t` (after a power loss). |
| 140 | 4  | u32 | `out_s` | Seconds out of band, counted excursions only, by the device's own count. |
| 144 | 4  | u32 | `longest_s` | Longest counted excursion, seconds. |
| 148 | 2  | i16 | `t_min` | Lowest reading since arming. 0x7FFF if none. |
| 150 | 2  | i16 | `t_max` | Highest reading since arming. 0x8000 if none. |
| 152 | 2  | u16 | `drops` | `DROP` records. |
| 154 | 2  | u16 | `boots` | `BOOT` records. |
| 156 | 2  | u16 | `taps` | `TAP` records, including the one that made this statement. |
| 158 | 2  | -   | reserved | Zero. |

The summary fields (`verdict` and from `readings` on) are the device's
running count, in uncorrected device time. They are what the tap shows.
They are signed, so they cannot be edited, but they are the device's
opinion. The full verifier (section 10) recomputes everything from the
log, and its numbers are the ones that count. The two should agree to
within the clock correction.

What a valid signature proves: this device's key signed this head, so
the seal record and every record up to `n` are exactly as the device
wrote them. It does not prove the logger was inside the box, or that
nobody warmed it. It does not prove the log is complete if the
statement is old; see the `nonce` and section 10.4.

## 7. The NFC link

The tag is an NFC Forum Type 2 tag holding one NDEF message with one URI
record. Any NFC phone opens the link in its browser with no app (on
iPhone, XS or newer, after the user taps the notification).

```
https://<host>/<path>#cw1.<M>.<S>.<P>
```

- `<M>`: the 160-byte statement, base64url, 214 characters.
- `<S>`: the 64-byte signature, base64url, 86 characters.
- `<P>`: the 65-byte public key, base64url, 87 characters.
- `<host>/<path>`: where the reading page is served, fixed at build time.

Everything is after `#`, so it is never sent to the web server.

The page decodes `M`, checks `SHA-256(P)[0:8] == key_id`, verifies `S`
over `M` with `P`, and shows the result. A valid signature with a key the
page does not know only shows that the statement is internally
consistent. The page says whether the key ID matches one it knows: the
key saved by the phone that sealed the trip, or the key ID printed on the
logger's label.

A new statement, with a fresh `t_sign` and signature, is made at every
tap, after the `TAP` record is appended.

**Length budget.** The fragment is `4 + 214 + 1 + 86 + 1 + 87 = 393`
characters. With up to 64 characters of host and path, the URI is at most
457 characters after the `https://` prefix, which the URI record stores
as the one byte 0x04. The NDEF record is then 1 header + 1 type length +
4 payload length + 1 type (`U`) + 1 prefix + 457 = 465 bytes, and the
Type 2 TLV around it is 4 + 465 + 1 terminator = 470 bytes. The NCS
Type 2 tag library holds up to 988 bytes of NDEF, so this fits with room
left. The firmware build fails if host and path are longer than 64
characters.

## 8. The Bluetooth LE service

The radio is off from sealing until an NFC tap through the lid or a press
of the trip button inside the box. Either one opens an advertising window
of 60 seconds, and the device remembers which one opened it; a connection keeps
it open, and the radio goes off again 10 seconds after the last
disconnect. Advertising name `CW-` plus the first 4 hex digits of the
key ID. Advertising data carries the service UUID.

Service UUID `ed950001-af93-4abb-9440-cc1d10b7e18c`.

| Characteristic | UUID | Properties | Use |
|----------------|------|------------|-----|
| Control | `ed950002-af93-4abb-9440-cc1d10b7e18c` | write, indicate | Commands in, responses out. |
| Data    | `ed950003-af93-4abb-9440-cc1d10b7e18c` | notify | Bulk log records during `READ_LOG`. |

The central must negotiate an ATT MTU of at least 247. Smaller MTUs get
status `MTU_TOO_SMALL` on every command. (Chrome on Android asks for 517
by itself.)

**Command:** `u8 opcode`, then the payload.
**Response** (indication on Control): `u8 opcode | 0x80`, `u8 status`,
then the payload. One command at a time; a second command before the
response gets `BUSY`.

Status codes: 0 `OK`, 1 `UNKNOWN_OPCODE`, 2 `BAD_LENGTH`, 3 `BAD_STATE`
(for example `COMMISSION` when already sealed), 4 `BAD_PARAM`,
5 `MTU_TOO_SMALL`, 6 `BUSY`, 7 `INTERNAL`.

| Op | Name | Payload in | Response payload | Allowed in |
|---:|------|------------|------------------|------------|
| 0x01 | `GET_INFO` | none | `u8 state` (section 9), `u8 clock`, `device_id` 8, `key_id` 8, `fw_build` 8, `u32 fw_version`, `u32 capacity`, `u32 n`, `u64 t_now` | any |
| 0x02 | `GET_PUBKEY` | none | 65-byte public key | any |
| 0x03 | `COMMISSION` | `u64 phone_ms`, `u16 period_s`, `shipment_id` 16, `note` 32, `i16 band_low`, `i16 band_high`, `u8 arm_mode`, `u8 drop_rule`, `u16 arm_delay_min`, `u16 alarm_delay_min`, `u16 single_limit_min`, `u16 total_limit_min` (72 bytes, in this order) | the 128-byte seal record | unsealed |
| 0x04 | `GET_SEAL` | none | the 128-byte seal record | sealed, arrived |
| 0x05 | `ARRIVE` | `u64 phone_ms` | the 16-byte `ARRIVE` record as written | sealed, arrived |
| 0x06 | `READ_LOG` | `u32 first`, `u32 count` (records `first` to `first + count - 1`; `count` 0 means to the end) | after the last notification: `u32 first`, `u32 sent` | sealed, arrived |
| 0x07 | `SIGN` | 16-byte nonce | `M` (160 bytes, kind 2) then the 64-byte signature | sealed, arrived |
| 0x08 | `NEW_TRIP` | `device_id` 8, as a confirmation | none | arrived, window opened by the button |

`COMMISSION` checks the parameters (`period_s` 10 to 3600,
`band_low < band_high`, `arm_mode` 0 to 3, `drop_rule` 0 or 1), records
`seal_t`, builds the seal record, stores it, sets `h0` and `n = 0`, and
the device is sealed. The first sample wake is `period_s` after `seal_t`.
Sample wakes are scheduled at `seal_t + k * period_s`, not relative to the
previous wake, so wake jitter does not add up.

`ARRIVE` appends an `ARRIVE` record whose `t` is the device time when the
command arrived. It may be sent more than once; the verifier uses the
last one. The first `ARRIVE` moves the trip to the arrived state.

`READ_LOG` sends records on Data. Each notification is `u32 seq` of its
first record, then up to 15 whole records (4 + 15 x 16 = 244 bytes at MTU
247). The phone can restart from any `first` after a dropped connection.

`SIGN` makes a kind-2 statement over the current head, with the phone's
nonce in it. A fresh random nonce from the phone shows the statement is
new, not a replay of an old one over a shorter log.

`NEW_TRIP` ends an arrived trip: the device marks the old log slots empty
(section 11), clears the seal and goes back to unsealed. The key stays
the same; the next trip has its own `h0`. It is accepted only when the
current radio window was opened by the trip button, so it needs a hand
inside the open box: a phone at the lid can read the log but never clear
it. In any other window it gets `BAD_STATE`. A sealed trip with no
arrival cannot be ended over the air at all. The only way to clear it is
a full erase through the debug port, which also wipes the key.

## 9. Trip states

```
UNSEALED --COMMISSION--> SEALED --ARRIVE--> ARRIVED --NEW_TRIP--> UNSEALED
```

`GET_INFO` state codes: 0 unsealed, 1 sealed, 2 arrived.

- **Unsealed.** No seal record, nothing is logged. The tap link carries a
  statement with `verdict` 0.
- **Sealed.** Sample wakes, drops, taps, button presses, boots and the
  daily cell reading are logged. No setting can be changed: `COMMISSION` gets `BAD_STATE`.
- **Arrived.** Logging goes on as in the sealed state, so a log read late
  still shows what happened after the arrival tap. The verifier judges the
  trip up to the last `ARRIVE` record.

## 10. How a log is judged

The verifier is given the seal record, the records `1..N`, a statement
`M` with its signature, and the public key. It runs these steps in order.

### 10.1 Integrity

1. The seal record has magic `CWSL`, version 1, zero reserved bytes, and
   settings in range (`clock` 0 or 1, `period_s` 10 to 3600,
   `band_low < band_high`, `arm_mode` 0 to 3, `drop_rule` 0 or 1).
2. Every record has `seq = n`, a known type and zero reserved bytes. A
   `READING` has `status` 0 to 2, and `temp` 0x8000 unless `status` is 0.
   A `FULL` record is the last record.
   The statement has magic `CWST`, version 1, `kind` 1 or 2, `verdict`
   0 to 3, no reserved flag bits, zero reserved bytes, and the seal
   record's `shipment_id`.
3. Rebuild `h0..hN`. `M.h0` must equal `h0`, `M.n` must be `N` and
   `M.head` must equal `hN`.
4. `SHA-256(public key)[0:8]` must equal `M.key_id` and the seal
   record's `key_id`. `M.device_id` must equal the seal's `device_id`.
5. The signature over `M` must verify.

Any failure gives **INVALID**, and nothing else is reported as fact.

### 10.2 Real time

Let `U0 = seal_phone_ms`, `T0 = seal_t`, and, from the last `ARRIVE`
record, `U1 = phone_ms`, `T1 = t`. Device time `t` (microseconds) maps to
real time

```
real_ms(t) = U0 + (t - T0) * k,   k = (U1 - U0) / (T1 - T0)   (ms per µs)
```

The device's clock error on this trip, printed next to the verdict, is

```
rate_error_ppm = ((T1 - T0) / 1000 / (U1 - U0) - 1) * 1e6
```

Positive means the device clock ran fast. Without an `ARRIVE` record,
`k = 0.001` (nominal), and the report says the time is uncorrected.

**Time breaks.** Device time restarts near zero after a power-on or
brown-out reset. If a record's `t` is less than the record before it,
the log has a time break at that record. Records after the break are on
a new, unanchored timebase: their order is known, their real time is
not. The verifier maps them with nominal rate from the arrival anchor if
it lies after the break, and otherwise does not place them in real time.
The gap itself is reported as unknown. With a time break before the
arrival anchor, `k` stays nominal and no clock error is given.

### 10.3 Readings, excursions and the verdict

1. **Arming.** Readings before arming are shown but not judged.
   `arm_mode` 0: armed at `T0`. 1: armed at the first `READING` with
   status 0 and `band_low <= temp <= band_high`. 2: armed at
   `T0 + arm_delay_min * 60e6`. 3: whichever of 1 and 2 is first.
   Records are walked in order; a record is after arming if arming
   happened at or before it. For modes 2 and 3, a time break before the
   delay ends arms the trip at the first record after the break, because
   the delay can no longer be measured. That is the strict choice.
2. **Coverage.** Each armed reading stands for the time from its own
   `t` to the next armed reading's `t` in the same timebase, at most
   `2 * period_s`. The last armed reading of the judged span stands for
   the time up to the span's end (the last `ARRIVE`, or the last record),
   at most `2 * period_s`. The last armed reading before a time break
   stands for one `period_s`; the gap after it is unknown, not no data.
   **Lead-in:** the time from arming to the first armed reading, and from
   the first record after a time break to the first reading after it, is
   not judged, up to `2 * period_s`. (The first sample comes one period
   after sealing by design.) Any armed time not covered and not lead-in
   is **no data**.
3. **Out of band** means status 0 and `temp < band_low` or
   `temp > band_high`. A reading with no value (status not 0) is no data
   for its whole coverage.
4. **Excursion:** a run of consecutive armed out-of-band readings, not
   broken by an in-band reading. A reading with no value neither ends a
   run nor adds to it. Its duration is the sum of their coverage, in
   real time. It is **counted** if its duration is at least
   `alarm_delay_min`.
5. **Fail** if any counted excursion is longer than `single_limit_min`
   (unless 0xFFFF), or the counted excursions together are longer than
   `total_limit_min` (unless 0xFFFF), or `drop_rule` is 1 and a `DROP`
   record falls after arming. A limit of 0 fails on any counted
   excursion, even one of zero length.
6. The judged span is from `T0` to the last `ARRIVE` record, or to the
   last record if there is none.

**Verdict**, first match wins:

- **INVALID**: section 10.1 failed.
- **FAIL**: a rule in step 5 failed.
- **INCOMPLETE**: no rule failed, but at least one of: no `ARRIVE`
  record; a time break; one unbroken stretch of no data longer than
  `alarm_delay_min` (or any no data, if that is 0) while armed; the trip
  never armed; a `FULL` record.
- **PASS**: otherwise.

### 10.4 What the report shows

The verdict; total counted time out of band; the longest counted
excursion with its start and end; the peak (the reading furthest outside
the band) with its time; minimum, maximum and average of the armed
readings; mean kinetic temperature; drops, boots and taps with their
times; no-data spans; time breaks; the trip clock error from 10.2; the
shipment ID, note, band and rules from the seal record; the key ID and
whether it is known; `kind` and `t_sign` of the statement, and whether
its nonce is the one this phone sent.

Mean kinetic temperature, over armed readings with status 0, with
`ΔH/R = 10000 K` and `Ti` in kelvin:

```
MKT = (ΔH/R) / -ln( (1/n) * Σ exp(-(ΔH/R) / Ti) )
```

It is shown after the time out of band, never instead of it.

## 11. Device storage (informative)

How the firmware keeps the log. Not part of the contract, but it explains
the rules above.

- The log partition (devicetree label `log`) holds `capacity` 16-byte
  slots. Record `n` is at offset `(n - 1) * 16`. The last slot is kept
  for `FULL`. The log does not wrap: overwriting the start would break
  the chain from `h0`.
- `n`, `hN` and the running summary live in retained RAM, guarded by a
  magic and a CRC, so a System OFF wake does not need to rehash the log.
  The seal record, and a checkpoint of `n` and `hN` every 60 records and
  at every event, live in ZMS in the `storage` partition.
- After a reset that loses retained RAM, the firmware loads the last
  checkpoint and scans forward from it, hashing each slot whose `seq` is
  the next number, and stops at the first that is not. So `NEW_TRIP`
  fills every slot the old trip used with 0xFF, or an old record could be
  taken as new.
- Before System OFF the firmware waits until the RRAM write buffer is
  empty (`nrf_rramc_empty_buffer_check`), or the last record would be
  lost.
- At 60 s per sample the 1108 KB log holds 70,911 records, about 49
  days. The sample period is in the seal record; a longer trip needs a
  longer period.

## 12. The log file

How a read-out is saved and passed around: by the phone when it exports a
log, by the PC bench client, and in the test vectors. One file holds
everything the verifier needs. Extension `.cwlog`.

| Offset | Size | Field |
|-------:|-----:|-------|
| 0   | 4   | ASCII `CWLF` |
| 4   | 1   | Version, 1 |
| 5   | 3   | Reserved, zero |
| 8   | 65  | Public key (section 1) |
| 73  | 160 | Statement `M` (section 6) |
| 233 | 64  | Signature over `M` |
| 297 | 128 | Seal record (section 4) |
| 425 | 16 each | Records 1 to N (section 2), in order |

The file length is `425 + 16 * N`. Nothing in the file is trusted until
section 10.1 passes: a file whose length is not of that form, or whose
header is wrong, is **INVALID**. The nonce the reader sent is not in the
file; the reader keeps it and checks it against `M.nonce`.
