"""A software stand-in for the logger, to make test trips.

It follows the firmware rules in FORMAT.md: sample wakes scheduled at
seal_t + k * period_s in device time, a daily CELL record, BOOT on a reset,
device time restarting after power loss, a TAP then ARRIVE then SIGN at
arrival. It signs with a software P-256 key derived from a fixed seed, so
the same spec always gives the same bytes. The key is for tests only.

The device's running summary in each statement is computed with
verify.judge in nominal (uncorrected) time. That stands in for the
firmware's own count; it is not an independent check of it.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from typing import Callable

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

from . import fmt
from .fmt import LogFile, Record, Seal, Statement
from .verify import judge

TEST_KEY_SEED = b"cold-witness test key 1 - never use on a device"
TEST_DEVICE_ID = bytes.fromhex("c0dec0ffee000001")
TEST_FW_BUILD = bytes.fromhex("92d78e5000000000")
TEST_FW_VERSION = (0 << 16) | (1 << 8) | 0
CAPACITY = 70912  # 1108 KB log partition / 16
LINK_BASE = "https://rahuljeyaraj.github.io/cold-witness-app/"

# 2026-12-07 09:00:00 UTC
DEFAULT_SEAL_MS = 1796634000000


def make_test_key(seed: bytes = TEST_KEY_SEED) -> ec.EllipticCurvePrivateKey:
    d = int.from_bytes(fmt.sha256(seed), "big") % (
        0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551 - 1
    ) + 1
    return ec.derive_private_key(d, ec.SECP256R1())


def pubkey_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )


def sign(key: ec.EllipticCurvePrivateKey, m: bytes) -> bytes:
    """Raw r || s over SHA-256(m), deterministic (RFC 6979)."""
    der = key.sign(m, ec.ECDSA(hashes.SHA256(), deterministic_signing=True))
    r, s = decode_dss_signature(der)
    return r.to_bytes(32, "big") + s.to_bytes(32, "big")


@dataclass
class Event:
    at_s: float  # true seconds after sealing
    kind: str  # drop, tap, button, reset_pin, power_loss
    arg: float = 0  # power_loss: seconds without power


@dataclass
class TripSpec:
    name: str
    duration_s: float  # true seconds from sealing to the arrival tap
    temp: Callable[[float], float] | None = None  # true seconds -> °C
    temps: list[float | None] | None = None  # or one value per reading
    period_s: int = 60
    band: tuple[int, int] = (200, 800)
    arm_mode: int = 0
    drop_rule: int = 0
    arm_delay_min: int = 0
    alarm_delay_min: int = 0
    single_limit_min: int = 0
    total_limit_min: int = fmt.NO_LIMIT
    ppm: float = 0.0  # device clock error, + runs fast
    clock: int = 1
    events: list[Event] = field(default_factory=list)
    no_value: set[int] = field(default_factory=set)  # reading numbers, from 1
    arrive: bool = True
    shipment_id: str = "CW-TEST-0001"
    note: str = ""
    seal_phone_ms: int = DEFAULT_SEAL_MS
    seal_t: int = 812_345_678  # device time at sealing, µs since power-on
    jitter_us: int = 2000  # wake latency, up to this
    noise_c: float = 0.03
    seed: int = 1


@dataclass
class Trip:
    spec: TripSpec
    seal: Seal
    seal_bytes: bytes
    records: list[Record]
    pubkey: bytes
    statement: bytes  # kind 2, at read-out
    signature: bytes
    nonce: bytes
    link: str | None  # from the arrival tap, kind 1
    logfile: bytes


def _flags(recs: list[Record], seal_t: int) -> int:
    f = 0
    prev = seal_t
    for r in recs:
        if r.type == fmt.ARRIVE:
            f |= fmt.FLAG_ARRIVED
        elif r.type == fmt.FULL:
            f |= fmt.FLAG_FULL
        elif r.type == fmt.READING and r.status != 0:
            f |= fmt.FLAG_NO_VALUE
        elif r.type == fmt.DROP:
            f |= fmt.FLAG_DROP
        if r.t < prev:
            f |= fmt.FLAG_TIME_BREAK
        prev = r.t
    return f


def statement_for(
    seal: Seal,
    seal_bytes: bytes,
    recs: list[Record],
    kind: int,
    t_sign: int,
    nonce: bytes = b"\0" * 16,
) -> bytes:
    """Build M the way the firmware would, from its records so far."""
    from .verify import chain

    h0, head = chain(seal_bytes, [r.pack() for r in recs])
    j = judge(seal, recs, nominal=True)
    d = j.device_summary()
    return Statement(
        kind=kind,
        verdict=d["verdict"],
        flags=_flags(recs, seal.seal_t),
        device_id=seal.device_id,
        key_id=seal.key_id,
        shipment_id=seal.shipment_id,
        h0=h0,
        n=len(recs),
        head=head,
        t_sign=t_sign,
        nonce=nonce,
        readings=sum(r.type == fmt.READING for r in recs),
        elapsed_s=max(0, (t_sign - seal.seal_t) // 1_000_000),
        out_s=d["out_s"],
        longest_s=d["longest_s"],
        t_min=d["t_min"],
        t_max=d["t_max"],
        drops=sum(r.type == fmt.DROP for r in recs),
        boots=sum(r.type == fmt.BOOT for r in recs),
        taps=sum(r.type == fmt.TAP for r in recs),
    ).pack()


def simulate(spec: TripSpec, key: ec.EllipticCurvePrivateKey | None = None) -> Trip:
    key = key or make_test_key()
    pub = pubkey_bytes(key)
    rng = random.Random(spec.seed)
    P = spec.period_s * 1_000_000
    rate = 1 + spec.ppm * 1e-6

    seal = Seal(
        clock=spec.clock,
        period_s=spec.period_s,
        device_id=TEST_DEVICE_ID,
        key_id=fmt.key_id_of(pub),
        fw_build=TEST_FW_BUILD,
        fw_version=TEST_FW_VERSION,
        capacity=CAPACITY,
        seal_phone_ms=spec.seal_phone_ms,
        seal_t=spec.seal_t,
        shipment_id=spec.shipment_id,
        note=spec.note,
        band_low=spec.band[0],
        band_high=spec.band[1],
        arm_mode=spec.arm_mode,
        drop_rule=spec.drop_rule,
        arm_delay_min=spec.arm_delay_min,
        alarm_delay_min=spec.alarm_delay_min,
        single_limit_min=spec.single_limit_min,
        total_limit_min=spec.total_limit_min,
        ff_threshold=0x02,
        ff_duration=0x06,
    )
    seal_bytes = seal.pack()

    # Device clock segments: (true start s, device time at that moment).
    seg_true0, seg_base = 0.0, spec.seal_t
    outages = sorted((e.at_s, e.at_s + e.arg) for e in spec.events if e.kind == "power_loss")

    def dev_t(true_s: float) -> int:
        return seg_base + round((true_s - seg_true0) * 1e6 * rate)

    def true_of(dev: int) -> float:
        return seg_true0 + (dev - seg_base) / (1e6 * rate)

    # Timeline items: (true_s, order, kind, payload). Device times are fixed
    # as the clock segments are walked in true-time order.
    end_s = spec.duration_s
    items: list[tuple[float, int, str, object]] = []
    for e in spec.events:
        if e.kind == "power_loss":
            continue
        items.append((e.at_s, 1, e.kind, None))

    recs: list[Record] = []

    def add(make: Callable[[int], Record]) -> Record:
        r = make(len(recs) + 1)
        recs.append(r)
        return r

    # Walk segment by segment.
    reading_no = 0
    seg_starts = [(0.0, spec.seal_t, False)] + [(b, 300_000, True) for _, b in outages]
    for si, (t0, base, after_power_loss) in enumerate(seg_starts):
        seg_true0, seg_base = t0, base
        seg_end = outages[si][0] if si < len(outages) else end_s
        timeline: list[tuple[float, int, str, object]] = []
        if after_power_loss:
            timeline.append((t0, 0, "boot_por", None))
        k = 1
        while True:
            due = seg_base + k * P
            ts = true_of(due)
            if ts >= seg_end or ts > end_s:
                break
            timeline.append((ts, 2, "reading", due))
            k += 1
        timeline += [x for x in items if t0 <= x[0] < seg_end]
        timeline.sort(key=lambda x: (x[0], x[1]))
        day_us = 86_400_000_000
        for ts, _, kind, payload in timeline:
            if kind == "reading":
                reading_no += 1
                t = payload + rng.randrange(0, spec.jitter_us + 1) if spec.jitter_us else payload
                if spec.temps is not None:
                    c = spec.temps[reading_no - 1]
                else:
                    c = spec.temp(ts) + rng.gauss(0, spec.noise_c)
                status = 1 if (reading_no in spec.no_value or c is None) else 0
                add(lambda s, t=t, c=c, st=status: Record.reading(
                    s, t, None if st else round(c * 100), st))
                # Daily cell reading, just after a sample wake.
                if (payload - seg_base) % day_us < P:
                    day = int(ts // 86400)
                    add(lambda s, t=t: Record.cell(s, t + 4_000, 3020 - 3 * day))
            elif kind == "boot_por":
                add(lambda s: Record.boot(s, seg_base, fmt.RESET_POR))
            elif kind == "reset_pin":
                add(lambda s, ts=ts: Record.boot(s, dev_t(ts), fmt.RESET_PIN))
            elif kind == "drop":
                add(lambda s, ts=ts: Record.drop(s, dev_t(ts), 0x3F))
            elif kind == "tap":
                add(lambda s, ts=ts: Record.tap(s, dev_t(ts)))
            elif kind == "button":
                add(lambda s, ts=ts: Record.button(s, dev_t(ts)))

    # Arrival: tap the box (the link), then ARRIVE and SIGN over Bluetooth.
    link = None
    if spec.arrive:
        tap = add(lambda s: Record.tap(s, dev_t(end_s)))
        m1 = statement_for(seal, seal_bytes, recs, fmt.KIND_TAP, tap.t + 40_000)
        link = fmt.make_link(LINK_BASE, m1, sign(key, m1), pub)
        arr_s = end_s + 20
        add(lambda s: Record.arrive(s, dev_t(arr_s), spec.seal_phone_ms + round(arr_s * 1000)))
        sign_s = end_s + 45
    else:
        sign_s = end_s
    nonce = fmt.sha256(spec.name.encode())[:16]
    m2 = statement_for(seal, seal_bytes, recs, fmt.KIND_READOUT, dev_t(sign_s), nonce)
    sig = sign(key, m2)
    lf = LogFile(pub, m2, sig, seal_bytes, [r.pack() for r in recs])
    return Trip(spec, seal, seal_bytes, recs, pub, m2, sig, nonce, link, lf.pack())
