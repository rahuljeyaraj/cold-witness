"""Judge a Cold-witness log: docs/FORMAT.md section 10.

`verify_log` checks integrity (10.1) and, only if that passes, judges the
trip (10.2 to 10.4). `judge` is the trip logic alone, used also by the
simulator to fill in the device's running summary.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

from . import fmt
from .fmt import (
    ARRIVE,
    BOOT,
    DROP,
    FULL,
    NO_LIMIT,
    READING,
    TAP,
    FormatError,
    LogFile,
    Record,
    Seal,
    Statement,
)

PASS = "PASS"
FAIL = "FAIL"
INCOMPLETE = "INCOMPLETE"
INVALID = "INVALID"

NOMINAL_K = 0.001  # ms of real time per µs of device time
MKT_DH_R = 10000.0  # ΔH/R in kelvin


# ---------------------------------------------------------------------------
# Signatures


def check_signature(pubkey: bytes, message: bytes, sig: bytes) -> bool:
    """ECDSA P-256 over SHA-256(message), signature raw r || s."""
    try:
        key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pubkey)
    except ValueError:
        return False
    if len(sig) != fmt.SIG_LEN:
        return False
    r = int.from_bytes(sig[:32], "big")
    s = int.from_bytes(sig[32:], "big")
    try:
        key.verify(encode_dss_signature(r, s), message, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return False
    return True


def chain(seal: bytes, records: list[bytes]) -> tuple[bytes, bytes]:
    """Section 5. Return (h0, hN)."""
    h0 = fmt.sha256(seal)
    h = h0
    for r in records:
        h = fmt.sha256(h + r)
    return h0, h


# ---------------------------------------------------------------------------
# The judged trip


@dataclass
class Excursion:
    first_seq: int
    last_seq: int
    start_ms: float | None  # real time of the first reading
    end_ms: float | None  # real time of the last reading plus its coverage
    duration_s: float
    peak: int  # reading furthest outside the band, 0.01 °C
    counted: bool = False


@dataclass
class Span:
    """A stretch of time: no data, or the unknown gap at a time break."""

    seg: int
    start_t: int
    end_t: int | None
    start_ms: float | None
    end_ms: float | None
    duration_s: float | None


@dataclass
class Row:
    """One READING, for the report and the chart."""

    seq: int
    seg: int
    t: int
    real_ms: float | None
    temp: int | None  # None when status is not 0
    status: int
    armed: bool
    judged: bool
    out: bool
    coverage_s: float


@dataclass
class Event:
    seq: int
    type: str
    seg: int
    t: int
    real_ms: float | None
    detail: str
    judged: bool


@dataclass
class Judgement:
    verdict: str  # PASS, FAIL or INCOMPLETE
    fail_reasons: list[str]
    incomplete_reasons: list[str]
    anchored: bool  # an ARRIVE anchor corrects the clock
    k: float  # ms per µs for segment 0
    rate_error_ppm: float | None
    arrive_seq: int | None
    span_end_seq: int | None
    time_breaks: list[int]  # seq of the first record after each break
    armed: bool
    armed_seq: int | None  # first record at or after arming
    armed_ms: float | None
    excursions: list[Excursion]
    out_s: float  # counted excursions only
    longest: Excursion | None  # longest counted excursion
    peak: tuple[int, int, float | None] | None  # (temp, seq, real_ms)
    t_min: int | None
    t_max: int | None
    t_avg: float | None  # 0.01 °C
    mkt: float | None  # °C
    n_judged_readings: int
    nodata: list[Span]
    nodata_s: float
    rows: list[Row]
    events: list[Event]
    after_span: int  # records after the judged span

    # Device-style summary, in the units of the signed statement.
    def device_summary(self) -> dict:
        return {
            "verdict": (
                fmt.DEV_FAIL
                if self.fail_reasons
                else (fmt.DEV_PASS_SO_FAR if self.armed else fmt.DEV_NOT_ARMED)
            ),
            "out_s": int(self.out_s),
            "longest_s": int(self.longest.duration_s) if self.longest else 0,
            "t_min": self.t_min if self.t_min is not None else 0x7FFF,
            "t_max": self.t_max if self.t_max is not None else fmt.NO_TEMP,
        }


def _out(seal: Seal, temp: int) -> bool:
    return temp < seal.band_low or temp > seal.band_high


def _beyond(seal: Seal, temp: int) -> int:
    """How far outside the band, 0.01 °C; 0 inside."""
    return max(seal.band_low - temp, temp - seal.band_high, 0)


def mean_kinetic(temps_c: list[float]) -> float:
    """Section 10.4. Temperatures in °C, result in °C."""
    n = len(temps_c)
    s = sum(math.exp(-MKT_DH_R / (t + 273.15)) for t in temps_c)
    return MKT_DH_R / -math.log(s / n) - 273.15


def judge(seal: Seal, recs: list[Record], nominal: bool = False) -> Judgement:
    """Sections 10.2 and 10.3 on records already known to be intact.

    nominal=True ignores the arrival anchor's rate (k = 0.001), which is how
    the device itself counts.
    """
    P = seal.period_s * 1_000_000
    P2 = 2 * P
    T0, U0 = seal.seal_t, seal.seal_phone_ms

    # Time breaks: device time going backwards (10.2), over all records.
    seg_of: list[int] = []
    breaks_all: list[tuple[int, int]] = []  # (index, seq)
    s, prev = 0, T0
    for i, r in enumerate(recs):
        if r.t < prev:
            s += 1
            breaks_all.append((i, r.seq))
        seg_of.append(s)
        prev = r.t

    # The judged span ends at the last ARRIVE (10.3 step 6).
    arrive_i = max((i for i, r in enumerate(recs) if r.type == ARRIVE), default=None)
    end_i = arrive_i if arrive_i is not None else len(recs) - 1
    span = recs[: end_i + 1]
    last_seg = seg_of[end_i] if end_i >= 0 else 0
    time_breaks = [seq for i, seq in breaks_all if i <= end_i]

    # Real time (10.2). origin[seg] = (T, U, k).
    origin: dict[int, tuple[int, float, float]] = {0: (T0, U0, NOMINAL_K)}
    anchored, rate_ppm = False, None
    anchor_note = None
    if arrive_i is not None:
        a = recs[arrive_i]
        T1, U1 = a.t, a.phone_ms
        if seg_of[arrive_i] == 0:
            if T1 > T0 and U1 > U0:
                anchored = True
                rate_ppm = ((T1 - T0) / 1000 / (U1 - U0) - 1) * 1e6
                if not nominal:
                    origin[0] = (T0, U0, (U1 - U0) / (T1 - T0))
            else:
                anchor_note = "arrival anchor is not after the seal; time uncorrected"
        else:
            origin[seg_of[arrive_i]] = (T1, U1, NOMINAL_K)

    def real_ms(sg: int, t: int) -> float | None:
        o = origin.get(sg)
        return None if o is None else o[1] + (t - o[0]) * o[2]

    def dur_s(sg: int, dt_us: float) -> float:
        k = origin.get(sg, (0, 0, NOMINAL_K))[2]
        return dt_us * k / 1000

    # Arming (10.3 step 1), walking the span in order.
    mode = seal.arm_mode
    arm_t2 = T0 + seal.arm_delay_min * 60_000_000
    armed = mode == 0
    arm_at: tuple[int, int] | None = (0, T0) if armed else None
    armed_seq = recs[0].seq if (armed and recs) else None
    armed_flags: list[bool] = []
    for i, r in enumerate(span):
        sg = seg_of[i]
        if not armed and mode in (2, 3):
            if sg > 0:
                # After a time break the delay cannot be measured; judge from
                # here on, which is the strict choice.
                armed, arm_at = True, (sg, r.t)
            elif r.t >= arm_t2:
                armed, arm_at = True, (0, arm_t2)
        if (
            not armed
            and mode in (1, 3)
            and r.type == READING
            and r.status == 0
            and not _out(seal, r.temp)
        ):
            armed, arm_at = True, (sg, r.t)
        if armed and armed_seq is None:
            armed_seq = r.seq
        armed_flags.append(armed)

    # Coverage and no data (10.3 step 2).
    cov: dict[int, int] = {}
    nodata_raw: list[tuple[int, int, int]] = []  # (seg, start_t, end_t)

    def gap(sg: int, a: int, b: int) -> None:
        if b > a:
            nodata_raw.append((sg, a, b))

    if arm_at is not None and span:
        for sg in sorted(set(seg_of[: end_i + 1])):
            if sg < arm_at[0]:
                continue
            idxs = [i for i in range(len(span)) if seg_of[i] == sg]
            seg_start = T0 if sg == 0 else span[idxs[0]].t
            seg_end = span[idxs[-1]].t
            start = arm_at[1] if sg == arm_at[0] else seg_start
            rd = [i for i in idxs if span[i].type == READING and armed_flags[i]]
            if not rd:
                gap(sg, start, seg_end)
                continue
            # Lead-in: arming to the first reading, up to 2 periods, is not
            # judged.
            gap(sg, start + P2, span[rd[0]].t)
            for j, i in enumerate(rd):
                t = span[i].t
                if j + 1 < len(rd):
                    b = span[rd[j + 1]].t
                elif sg == last_seg:
                    b = seg_end
                else:
                    b = None  # a time break follows; the gap is unknown
                if b is None:
                    c = P
                else:
                    c = min(b - t, P2)
                    gap(sg, t + P2, b)
                if span[i].status != 0:
                    gap(sg, t, t + c)
                    c = 0
                cov[i] = c

    # Merge touching no-data stretches and convert to real time.
    nodata_raw.sort()
    merged: list[list[int]] = []
    for sg, a, b in nodata_raw:
        if merged and merged[-1][0] == sg and a <= merged[-1][2]:
            merged[-1][2] = max(merged[-1][2], b)
        else:
            merged.append([sg, a, b])
    nodata = [
        Span(sg, a, b, real_ms(sg, a), real_ms(sg, b), dur_s(sg, b - a))
        for sg, a, b in merged
    ]
    nodata_s = sum(x.duration_s for x in nodata)

    # Excursions (10.3 steps 3 and 4).
    excursions: list[Excursion] = []
    cur: Excursion | None = None
    for i in sorted(cov):
        r = span[i]
        if r.status != 0:
            continue  # no data neither ends nor extends an excursion
        sg = seg_of[i]
        if _out(seal, r.temp):
            end_ms = real_ms(sg, r.t + cov[i])
            if cur is None:
                cur = Excursion(r.seq, r.seq, real_ms(sg, r.t), end_ms, 0.0, r.temp)
            cur.last_seq = r.seq
            cur.end_ms = end_ms
            cur.duration_s += dur_s(sg, cov[i])
            if _beyond(seal, r.temp) > _beyond(seal, cur.peak):
                cur.peak = r.temp
        elif cur is not None:
            excursions.append(cur)
            cur = None
    if cur is not None:
        excursions.append(cur)
    alarm_s = seal.alarm_delay_min * 60
    for e in excursions:
        e.counted = e.duration_s >= alarm_s
    counted = [e for e in excursions if e.counted]
    out_s = sum(e.duration_s for e in counted)
    longest = max(counted, key=lambda e: e.duration_s, default=None)

    # Fail rules (10.3 step 5). A limit of 0 fails on any counted excursion.
    fail: list[str] = []
    single, total = seal.single_limit_min, seal.total_limit_min
    if single != NO_LIMIT and any(
        single == 0 or e.duration_s > single * 60 for e in counted
    ):
        fail.append(
            "an excursion went past the single limit of "
            f"{single} min (longest {longest.duration_s / 60:.1f} min)"
        )
    if total != NO_LIMIT and counted and (total == 0 or out_s > total * 60):
        fail.append(
            f"time out of band {out_s / 60:.1f} min is past the total limit "
            f"of {total} min"
        )
    if seal.drop_rule == 1:
        drops = [r.seq for i, r in enumerate(span) if r.type == DROP and armed_flags[i]]
        if drops:
            fail.append(f"drop after arming (record {drops[0]}) and the drop rule is on")

    # Incomplete (10.3 verdict).
    inc: list[str] = []
    if arrive_i is None:
        inc.append("no arrival anchor")
    if anchor_note:
        inc.append(anchor_note)
    if time_breaks:
        inc.append(
            "time break after power loss at record "
            + ", ".join(str(x) for x in time_breaks)
        )
    longest_gap = max((x.duration_s for x in nodata), default=0.0)
    if (alarm_s == 0 and longest_gap > 0) or (alarm_s > 0 and longest_gap > alarm_s):
        inc.append(f"no data for {longest_gap / 60:.1f} min while armed")
    if arm_at is None:
        inc.append("the trip never armed")
    if any(r.type == FULL for r in recs):
        inc.append("the log is full")

    verdict = FAIL if fail else (INCOMPLETE if inc else PASS)

    # Statistics over armed readings with a value (10.4).
    vals = [span[i].temp for i in sorted(cov) if span[i].status == 0]
    peak = None
    outs = [i for i in sorted(cov) if span[i].status == 0 and _out(seal, span[i].temp)]
    if outs:
        pi = max(outs, key=lambda i: _beyond(seal, span[i].temp))
        peak = (span[pi].temp, span[pi].seq, real_ms(seg_of[pi], span[pi].t))

    rows: list[Row] = []
    events: list[Event] = []
    for i, r in enumerate(recs):
        sg = seg_of[i]
        judged = i <= end_i
        is_armed = judged and armed_flags[i]
        if r.type == READING:
            temp = r.temp if r.status == 0 else None
            rows.append(
                Row(
                    r.seq,
                    sg,
                    r.t,
                    real_ms(sg, r.t),
                    temp,
                    r.status,
                    is_armed,
                    judged,
                    temp is not None and _out(seal, temp),
                    dur_s(sg, cov.get(i, 0)),
                )
            )
        else:
            events.append(
                Event(r.seq, fmt.TYPE_NAMES.get(r.type, f"0x{r.type:02x}"), sg, r.t,
                      real_ms(sg, r.t),
                      _detail(r), judged)
            )

    return Judgement(
        verdict=verdict,
        fail_reasons=fail,
        incomplete_reasons=inc,
        anchored=anchored and not nominal,
        k=origin[0][2],
        rate_error_ppm=rate_ppm,
        arrive_seq=recs[arrive_i].seq if arrive_i is not None else None,
        span_end_seq=span[-1].seq if span else None,
        time_breaks=time_breaks,
        armed=arm_at is not None,
        armed_seq=armed_seq,
        armed_ms=real_ms(*arm_at) if arm_at else None,
        excursions=excursions,
        out_s=out_s,
        longest=longest,
        peak=peak,
        t_min=min(vals) if vals else None,
        t_max=max(vals) if vals else None,
        t_avg=sum(vals) / len(vals) if vals else None,
        mkt=mean_kinetic([v / 100 for v in vals]) if vals else None,
        n_judged_readings=len(vals),
        nodata=nodata,
        nodata_s=nodata_s,
        rows=rows,
        events=events,
        after_span=len(recs) - len(span),
    )


def _detail(r: Record) -> str:
    if r.type == BOOT:
        bits = [fmt.RESET_NAMES.get(b, f"bit{b}") for b in range(32) if r.cause >> b & 1]
        return "cause " + ("+".join(bits) if bits else "none")
    if r.type == DROP:
        return f"ff_src 0x{r.ff_src:02x}"
    if r.type == fmt.CELL:
        return f"{r.millivolts} mV"
    if r.type == ARRIVE:
        return f"phone time {r.phone_ms} ms"
    return ""


# ---------------------------------------------------------------------------
# Whole-log check


@dataclass
class Report:
    verdict: str
    invalid_reasons: list[str] = field(default_factory=list)
    seal: Seal | None = None
    statement: Statement | None = None
    pubkey: bytes | None = None
    key_id: bytes | None = None
    key_known: bool | None = None  # None: no known keys given
    nonce_match: bool | None = None  # None: no nonce given
    n: int = 0
    h0: bytes | None = None
    head: bytes | None = None
    judgement: Judgement | None = None
    device_agrees: list[str] = field(default_factory=list)  # disagreements


def _integrity(lf: LogFile) -> tuple[list[str], Seal | None, Statement | None, list[Record]]:
    """Section 10.1. Returns (reasons, seal, statement, records)."""
    why: list[str] = []
    try:
        seal = Seal.parse(lf.seal)
    except FormatError as e:
        return [str(e)], None, None, []
    try:
        m = Statement.parse(lf.statement)
    except FormatError as e:
        return [str(e)], seal, None, []

    # 1. Seal record.
    if seal.magic != b"CWSL" or seal.version != fmt.FORMAT_VERSION:
        why.append("seal record has the wrong magic or version")
    if seal.reserved != b"\0" * 8:
        why.append("seal record reserved bytes are not zero")
    if (
        seal.clock > 1
        or not 10 <= seal.period_s <= 3600
        or seal.band_low >= seal.band_high
        or seal.arm_mode > 3
        or seal.drop_rule > 1
    ):
        why.append("seal record has a setting out of range")

    # 2. Records.
    recs: list[Record] = []
    for n, raw in enumerate(lf.records, start=1):
        r = Record.parse(raw)
        if r.seq != n:
            why.append(f"record {n} has seq {r.seq}")
            break
        if r.type not in fmt.TYPE_NAMES or not fmt.reserved_ok(r):
            why.append(f"record {n} has an unknown type or non-zero reserved bytes")
            break
        if r.type == FULL and n != len(lf.records):
            why.append(f"record {n} is FULL but more records follow it")
            break
        recs.append(r)

    # Statement shape.
    if m.magic != b"CWST" or m.version != fmt.FORMAT_VERSION:
        why.append("statement has the wrong magic or version")
    if m.kind not in (fmt.KIND_TAP, fmt.KIND_READOUT) or m.verdict > 3:
        why.append("statement kind or verdict out of range")
    if m.flags & ~fmt.FLAGS_KNOWN or m.reserved != b"\0\0":
        why.append("statement reserved bits are not zero")
    if m.shipment_id != seal.shipment_id:
        why.append("statement shipment ID differs from the seal record")

    # 3. Chain.
    h0, head = chain(lf.seal, lf.records)
    if m.h0 != h0:
        why.append("statement h0 does not match the seal record")
    if m.n != len(lf.records):
        why.append(f"statement covers {m.n} records but the log has {len(lf.records)}")
    if m.head != head:
        why.append("chain head does not match the statement")

    # 4. Keys and device.
    kid = fmt.key_id_of(lf.pubkey)
    if kid != m.key_id or kid != seal.key_id:
        why.append("key ID does not match the public key")
    if m.device_id != seal.device_id:
        why.append("statement device ID differs from the seal record")

    # 5. Signature.
    if not check_signature(lf.pubkey, lf.statement, lf.signature):
        why.append("signature does not verify")

    return why, seal, m, recs


def verify_log(
    data: bytes,
    nonce: bytes | None = None,
    known_keys: list[bytes] | None = None,
) -> Report:
    """Check a log file (FORMAT.md section 12) and judge the trip.

    nonce: the 16 bytes this phone sent with SIGN, if any.
    known_keys: key IDs (8 bytes) the reader already trusts.
    """
    try:
        lf = LogFile.parse(data)
    except FormatError as e:
        return Report(INVALID, [str(e)])

    why, seal, m, recs = _integrity(lf)
    rep = Report(INVALID, why, seal, m, lf.pubkey, fmt.key_id_of(lf.pubkey))
    rep.n = len(lf.records)
    if known_keys is not None:
        rep.key_known = rep.key_id in known_keys
    if nonce is not None and m is not None:
        rep.nonce_match = m.nonce == nonce
    if why:
        return rep

    rep.h0, rep.head = m.h0, m.head
    j = judge(seal, recs)
    rep.judgement = j
    rep.verdict = j.verdict
    rep.device_agrees = _compare_device(m, seal, recs, j)
    return rep


def _compare_device(m: Statement, seal: Seal, recs: list[Record], j: Judgement) -> list[str]:
    """Where the device's signed running summary differs from the verifier.

    The device counts in uncorrected time, so its seconds may differ by the
    clock error; a difference here is reported, not judged.
    """
    diffs = []
    counts = {
        "readings": sum(r.type == READING for r in recs),
        "drops": sum(r.type == DROP for r in recs),
        "boots": sum(r.type == BOOT for r in recs),
        "taps": sum(r.type == TAP for r in recs),
    }
    for k, v in counts.items():
        if getattr(m, k) != v:
            diffs.append(f"{k}: device says {getattr(m, k)}, log has {v}")
    # Seconds: allow the clock error plus one second of rounding.
    slack = 1 + (abs(j.rate_error_ppm or 0) * 1e-6 * max(j.out_s, 1))
    if abs(m.out_s - j.out_s) > slack:
        diffs.append(f"out of band: device says {m.out_s} s, verifier {j.out_s:.0f} s")
    return diffs


# ---------------------------------------------------------------------------
# Link check (FORMAT.md section 7)


@dataclass
class LinkReport:
    valid: bool
    reasons: list[str]
    statement: Statement | None = None
    key_id: bytes | None = None
    key_known: bool | None = None


def verify_link(url: str, known_keys: list[bytes] | None = None) -> LinkReport:
    try:
        m_raw, sig, pub = fmt.parse_link(url)
        m = Statement.parse(m_raw)
    except FormatError as e:
        return LinkReport(False, [str(e)])
    why = []
    kid = fmt.key_id_of(pub)
    if m.magic != b"CWST" or m.version != fmt.FORMAT_VERSION:
        why.append("statement has the wrong magic or version")
    if kid != m.key_id:
        why.append("key ID does not match the public key")
    if not check_signature(pub, m_raw, sig):
        why.append("signature does not verify")
    rep = LinkReport(not why, why, m, kid)
    if known_keys is not None:
        rep.key_known = kid in known_keys
    return rep
