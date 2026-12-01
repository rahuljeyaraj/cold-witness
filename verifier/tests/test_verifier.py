import dataclasses
import math
import random

import pytest

from coldwitness import fmt
from coldwitness.sim import simulate, make_test_key, pubkey_bytes
from coldwitness.trips import HAND_TEMPS, TRIPS
from coldwitness.verify import FAIL, INCOMPLETE, INVALID, PASS, verify_link, verify_log

_cache = {}


def trip(name, **changes):
    spec = TRIPS[name][0]
    if changes:
        spec = dataclasses.replace(spec, **changes)
    key = (name, repr(sorted(changes.items())))
    if key not in _cache:
        _cache[key] = simulate(spec)
    return _cache[key]


def check(t, **kw):
    return verify_log(t.logfile, t.nonce, **kw)


# --- every trip gets the verdict it was built for --------------------------


@pytest.mark.parametrize("name", list(TRIPS))
def test_expected_verdict(name):
    rep = check(trip(name))
    assert rep.verdict == TRIPS[name][1], (rep.invalid_reasons, rep.judgement)


@pytest.mark.parametrize("name", list(TRIPS))
def test_device_summary_agrees(name):
    assert check(trip(name)).device_agrees == []


@pytest.mark.parametrize("name", list(TRIPS))
def test_link_from_arrival_tap(name):
    t = trip(name)
    if t.link is None:
        pytest.skip("no arrival tap")
    rep = verify_link(t.link)
    assert rep.valid
    assert rep.statement.kind == fmt.KIND_TAP
    assert len(t.link) - len("https://") <= 457


# --- the arming rule (milestone) -------------------------------------------


def test_warm_seal_passes_only_because_of_arming():
    assert check(trip("warm_seal")).verdict == PASS
    rep = check(trip("warm_seal", arm_mode=0))
    assert rep.verdict == FAIL
    # Cooling from 21 °C to 8 °C takes about an hour.
    assert 55 * 60 < rep.judgement.out_s < 70 * 60


@pytest.mark.parametrize(
    "mode,delay,verdict",
    [
        (2, 90, PASS),  # armed 90 min after sealing, it is cold by then
        (2, 30, FAIL),  # armed at 30 min, still warm
        (3, 30, FAIL),  # delay comes first
        (3, 120, PASS),  # the in-band reading at about 62 min comes first
    ],
)
def test_arm_delay_modes(mode, delay, verdict):
    assert check(trip("warm_seal", arm_mode=mode, arm_delay_min=delay)).verdict == verdict


def test_never_armed_is_incomplete():
    rep = check(trip("warm_seal", arm_mode=2, arm_delay_min=5000))
    assert rep.verdict == INCOMPLETE
    assert not rep.judgement.armed


# --- rules -------------------------------------------------------------------


def test_excursion_blip_not_counted():
    j = check(trip("excursion")).judgement
    assert len(j.excursions) == 2
    counted = [e for e in j.excursions if e.counted]
    assert len(counted) == 1
    assert 45 * 60 < counted[0].duration_s < 55 * 60
    blip = [e for e in j.excursions if not e.counted][0]
    assert blip.duration_s < 10 * 60


def test_excursion_within_limits_passes():
    assert check(trip("excursion", single_limit_min=60, total_limit_min=60)).verdict == PASS


def test_drop_reported_only_passes():
    rep = check(trip("drop", drop_rule=0))
    assert rep.verdict == PASS
    assert [e.type for e in rep.judgement.events].count("DROP") == 1


def test_strict_default_fails_on_one_reading():
    temps = [5.0] * 8
    temps[4] = 8.01
    rep = check(trip("hand", temps=temps, single_limit_min=0, total_limit_min=fmt.NO_LIMIT))
    assert rep.verdict == FAIL


def test_reading_with_no_value():
    strict = check(trip("no_arrival", arrive=True, no_value=frozenset({300})))
    assert strict.verdict == INCOMPLETE
    assert strict.judgement.nodata_s == pytest.approx(60, abs=1)
    lenient = check(trip("no_arrival", arrive=True, no_value=frozenset({300}), alarm_delay_min=5))
    assert lenient.verdict == PASS


def test_reset_button_is_an_event_not_a_break():
    j = check(trip("reset_button")).judgement
    assert j.time_breaks == []
    boots = [e for e in j.events if e.type == "BOOT"]
    assert len(boots) == 1 and "PIN" in boots[0].detail


def test_button_press_is_logged():
    rep = check(trip("box_opened"))
    assert rep.verdict == PASS
    presses = [e for e in rep.judgement.events if e.type == "BUTTON"]
    assert len(presses) == 1
    # Pressed at hour 26:12 after a 09:00 seal.
    at = TRIPS["box_opened"][0].seal_phone_ms + (26 * 3600 + 12 * 60) * 1000
    assert presses[0].real_ms == pytest.approx(at, abs=1)


def test_unknown_event_type_is_invalid():
    # 0x09 is reserved: a log containing it is rejected, even re-signed.
    spec = TRIPS["hand"][0]
    t = simulate(spec)
    recs = list(t.records)
    recs[2] = fmt.Record(recs[2].seq, 0x09, recs[2].t)
    from coldwitness.sim import make_test_key, sign, statement_for

    m = statement_for(t.seal, t.seal_bytes, recs, fmt.KIND_READOUT, recs[-1].t + 1)
    lf = fmt.LogFile(t.pubkey, m, sign(make_test_key(), m), t.seal_bytes,
                     [r.pack() for r in recs])
    rep = verify_log(lf.pack())
    assert rep.verdict == INVALID
    assert any("unknown type" in w for w in rep.invalid_reasons)


def test_power_loss_places_both_sides():
    t = trip("power_loss")
    j = check(t).judgement
    assert len(j.time_breaks) == 1
    assert not j.anchored and j.rate_error_ppm is None
    brk = j.time_breaks[0]
    after = [r for r in j.rows if r.seq > brk]
    before = [r for r in j.rows if r.seq < brk]
    # Before: nominal from the seal. After: nominal back from the arrival.
    assert all(r.real_ms is not None for r in after + before)
    # The power came back at 20:31 + 37 min; the first reading is one period on.
    back_ms = t.spec.seal_phone_ms + (20 * 3600 + 31 + 37 * 60 + 60) * 1000
    assert after[0].real_ms == pytest.approx(back_ms, abs=2000)


# --- clock correction ------------------------------------------------------


@pytest.mark.parametrize("name", ["clean", "excursion", "drop", "reset_button", "warm_seal"])
def test_clock_error_recovered(name):
    j = check(trip(name)).judgement
    assert j.anchored
    assert j.rate_error_ppm == pytest.approx(TRIPS[name][0].ppm, abs=0.01)


def test_uncorrected_without_arrival():
    j = check(trip("no_arrival")).judgement
    assert not j.anchored and j.k == 0.001


# --- the hand calculation --------------------------------------------------
#
# Hand trip: sealed at device time 1 s, period 600 s, no clock error.
# Readings at 600, 1200, ..., 4800 s after sealing:
#     5.00  6.00  9.00  10.00  7.00  1.50  4.00  5.00
# Arrival tap at 5080 s, ARRIVE at 5100 s.
# Coverage: each reading covers 600 s to the next one; the last covers
# 5100 - 4800 = 300 s up to the arrival.
# Excursions: 9.00 and 10.00 (2 x 600 = 1200 s), then 1.50 (600 s).
# Counted (alarm delay 0): both. Out of band 1800 s = 30 min.
# Single limit 30 min: 20 min is fine. Total limit 25 min: 30 > 25, FAIL.
# Average (5 + 6 + 9 + 10 + 7 + 1.5 + 4 + 5) / 8 = 47.5 / 8 = 5.9375 °C.
# Peak: 10.00 is 2.00 above the band, 1.50 is 0.50 below; peak is 10.00.


def test_hand_numbers():
    rep = check(trip("hand"))
    j = rep.judgement
    assert rep.verdict == FAIL
    assert rep.n == 10  # 8 readings, the arrival tap, ARRIVE
    assert j.anchored and j.rate_error_ppm == 0.0 and j.k == 0.001
    assert [r.coverage_s for r in j.rows] == [600, 600, 600, 600, 600, 600, 600, 300]
    assert [(e.first_seq, e.last_seq, e.duration_s) for e in j.excursions] == [
        (3, 4, 1200.0),
        (6, 6, 600.0),
    ]
    assert j.out_s == 1800.0
    assert j.longest.duration_s == 1200.0
    assert j.peak[0] == 1000 and j.peak[1] == 4
    assert (j.t_min, j.t_max) == (150, 1000)
    assert j.t_avg == pytest.approx(593.75)
    assert j.nodata == []
    assert len(j.fail_reasons) == 1 and "total limit" in j.fail_reasons[0]
    # MKT, written out: 10000 / -ln(mean(exp(-10000 / (T + 273.15)))).
    ks = [x + 273.15 for x in HAND_TEMPS]
    mean = sum(math.exp(-10000 / k) for k in ks) / 8
    assert j.mkt == pytest.approx(10000 / -math.log(mean) - 273.15, abs=1e-9)
    assert 5.9375 < j.mkt < 7.0  # MKT weighs warm readings more: above the average
    # Real time of the peak: seal + 2400 s.
    assert j.peak[2] == TRIPS["hand"][0].seal_phone_ms + 2400_000


def test_hand_alarm_delay_drops_short_excursion():
    # With a 15-minute delay the 10-minute excursion is not counted: 20 min out,
    # under both limits.
    rep = check(trip("hand", alarm_delay_min=15))
    assert rep.verdict == PASS
    assert rep.judgement.out_s == 1200.0


# --- integrity: any one-byte edit is INVALID -------------------------------


def test_every_byte_of_hand_log():
    data = trip("hand").logfile
    for i in range(len(data)):
        for x in (0x01, 0x80):
            bad = bytearray(data)
            bad[i] ^= x
            assert verify_log(bytes(bad)).verdict == INVALID, f"byte {i} xor {x:#x}"


def test_random_bytes_of_clean_log():
    data = trip("clean").logfile
    rng = random.Random(4)
    for _ in range(200):
        i = rng.randrange(len(data))
        bad = bytearray(data)
        bad[i] ^= rng.randrange(1, 256)
        assert verify_log(bytes(bad)).verdict == INVALID, f"byte {i}"


def test_cut_or_extend_log_is_invalid():
    data = trip("clean").logfile
    assert verify_log(data[:-16]).verdict == INVALID
    assert verify_log(data[:-1]).verdict == INVALID
    extra = fmt.Record.reading(5766, 2**40, 450).pack()
    assert verify_log(data + extra).verdict == INVALID


def test_other_key_is_valid_but_not_known():
    t = trip("hand")
    mine = fmt.key_id_of(t.pubkey)
    assert check(t, known_keys=[mine]).key_known is True
    other = simulate(TRIPS["hand"][0], key=make_test_key(b"someone else"))
    rep = verify_log(other.logfile, other.nonce, known_keys=[mine])
    assert rep.verdict == FAIL  # the trip is judged...
    assert rep.key_known is False  # ...but the reader is told it does not know the key


def test_old_statement_nonce_mismatch():
    t = trip("hand")
    assert verify_log(t.logfile, t.nonce).nonce_match is True
    assert verify_log(t.logfile, b"\x55" * 16).nonce_match is False


def test_edited_link_is_invalid():
    link = trip("clean").link
    head, frag = link.split("#")
    parts = frag.split(".")
    for p in (1, 2, 3):
        s = parts[p]
        i = len(s) // 2
        swapped = s[:i] + ("A" if s[i] != "A" else "B") + s[i + 1 :]
        bad = head + "#" + ".".join(parts[:p] + [swapped] + parts[p + 1 :])
        assert not verify_link(bad).valid, f"part {p}"


def test_record_layout():
    r = fmt.Record.reading(1, 0x0102030405, -1234)
    b = r.pack()
    assert len(b) == 16
    assert b[:3] == b"\x01\x00\x00" and b[3] == fmt.READING
    assert b[4:10] == bytes.fromhex("050403020100")
    assert fmt.Record.parse(b).temp == -1234


def test_key_id():
    pub = pubkey_bytes(make_test_key())
    assert len(pub) == 65 and pub[0] == 4
    assert fmt.key_id_of(pub) == fmt.sha256(pub)[:8]
