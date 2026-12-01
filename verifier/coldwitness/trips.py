"""The test trips. Each one has the verdict it is built to get.

Sealing is at 2026-12-07 09:00 UTC. Band 2 to 8 °C unless said.
"""

from __future__ import annotations

import math

from .sim import Event, TripSpec

DAY = 86400.0
HOUR = 3600.0


def fridge(t: float) -> float:
    """A fridge: 4.5 °C, a daily swing of 0.6, a 30-minute compressor cycle."""
    return 4.5 + 0.6 * math.sin(2 * math.pi * t / DAY) + 0.25 * math.sin(2 * math.pi * t / 1800)


def plateau(t: float, start: float, length: float, level: float, ramp: float = 300) -> float:
    """0 outside, rises to `level` over `ramp` s, holds, falls over `ramp` s."""
    if t < start or t > start + length:
        return 0.0
    x = min(t - start, start + length - t, ramp) / ramp
    return level * x


def excursion_temp(t: float) -> float:
    base = fridge(t)
    # Door left open on day 2 at 14:00: about 45 minutes over 8 °C.
    main = plateau(t, 29 * HOUR, 55 * 60, 11.0 - 4.5, ramp=300)
    # A short blip on day 3, about 5 minutes over 8 °C: under the alarm delay.
    blip = plateau(t, 60 * HOUR, 7 * 60, 8.9 - 4.5, ramp=60)
    return base + main + blip


def warm_temp(t: float) -> float:
    """Sealed at 21 °C on the bench, cools into the band in about an hour."""
    return fridge(t) + (21.0 - 4.5) * math.exp(-t / 2400)


# name -> (spec, expected verdict, one-line description)
TRIPS: dict[str, tuple[TripSpec, str, str]] = {}


def _add(spec: TripSpec, verdict: str, desc: str) -> None:
    TRIPS[spec.name] = (spec, verdict, desc)


_add(
    TripSpec(
        name="clean",
        duration_s=4 * DAY,
        temp=fridge,
        ppm=-12.7,
        events=[Event(50 * HOUR, "tap")],
        shipment_id="CW-CLEAN-01",
        note="four days in a fridge",
        seed=11,
    ),
    "PASS",
    "Four days at 60 s in a fridge, strict rules, crystal at -12.7 ppm, one tap on the way.",
)

_add(
    TripSpec(
        name="excursion",
        duration_s=4 * DAY,
        temp=excursion_temp,
        ppm=8.2,
        alarm_delay_min=10,
        single_limit_min=30,
        total_limit_min=60,
        shipment_id="CW-EXCUR-01",
        note="door open on day 2",
        seed=12,
    ),
    "FAIL",
    "Four days; a 45-minute excursion to 11 °C breaks the 30-minute single limit; "
    "a 5-minute blip is under the 10-minute alarm delay and not counted.",
)

_add(
    TripSpec(
        name="drop",
        duration_s=2 * DAY,
        temp=fridge,
        ppm=-3.1,
        drop_rule=1,
        events=[Event(30 * HOUR + 17, "drop")],
        shipment_id="CW-DROP-01",
        note="dropped on day 2",
        seed=13,
    ),
    "FAIL",
    "Two days in band, but a drop at hour 30 and the drop rule is on.",
)

_add(
    TripSpec(
        name="reset_button",
        duration_s=2 * DAY,
        temp=fridge,
        ppm=5.5,
        events=[Event(20 * HOUR + 31, "reset_pin")],
        shipment_id="CW-RESET-01",
        note="reset pressed at hour 20",
        seed=14,
    ),
    "PASS",
    "Two days; the reset button is pressed at hour 20. Device time keeps running, "
    "so the press is an event mark and the trip still passes.",
)

_add(
    TripSpec(
        name="box_opened",
        duration_s=2 * DAY,
        temp=fridge,
        ppm=2.4,
        events=[Event(26 * HOUR + 12 * 60, "button")],
        shipment_id="CW-OPEN-01",
        note="trip button pressed at hour 26",
        seed=19,
    ),
    "PASS",
    "Two days in band; the trip button inside the box is pressed at hour 26. "
    "The press is logged, so the reader sees the box was opened, but the "
    "temperature rules still pass.",
)

_add(
    TripSpec(
        name="power_loss",
        duration_s=2 * DAY,
        temp=fridge,
        ppm=-7.0,
        events=[Event(20 * HOUR + 31, "power_loss", 37 * 60)],
        shipment_id="CW-POWER-01",
        note="cell out for 37 min at hour 20",
        seed=15,
    ),
    "INCOMPLETE",
    "Two days; power is lost for 37 minutes at hour 20. Device time restarts, so "
    "the log has a time break and an unknown gap.",
)

_add(
    TripSpec(
        name="warm_seal",
        duration_s=2 * DAY,
        temp=warm_temp,
        ppm=310.0,
        clock=0,
        arm_mode=1,
        shipment_id="CW-WARM-01",
        note="sealed at 21 C, armed in band",
        seed=16,
    ),
    "PASS",
    "Sealed at 21 °C on the bench, cools into the band in about an hour. Passes only "
    "because it arms at the first reading inside the band. RC clock at +310 ppm.",
)

_add(
    TripSpec(
        name="no_arrival",
        duration_s=1 * DAY,
        temp=fridge,
        ppm=-12.7,
        arrive=False,
        shipment_id="CW-NOARR-01",
        note="read before arrival",
        seed=17,
    ),
    "INCOMPLETE",
    "One day, read out with no arrival anchor: times are uncorrected.",
)

# Small enough to check by hand. Period 600 s, no clock error, no jitter.
HAND_TEMPS = [5.00, 6.00, 9.00, 10.00, 7.00, 1.50, 4.00, 5.00]
_add(
    TripSpec(
        name="hand",
        duration_s=5080,
        temps=HAND_TEMPS,
        period_s=600,
        alarm_delay_min=0,
        single_limit_min=30,
        total_limit_min=25,
        ppm=0.0,
        jitter_us=0,
        noise_c=0.0,
        seal_t=1_000_000,
        shipment_id="CW-HAND-01",
        note="eight readings",
        seed=18,
    ),
    "FAIL",
    "Eight readings 600 s apart; two excursions of 20 and 10 minutes make 30 minutes "
    "out of band, past the 25-minute total limit. Small enough to check by hand.",
)
