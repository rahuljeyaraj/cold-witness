"""Byte layouts from docs/FORMAT.md, version 1.

Everything here is pure packing and parsing. Rules about what a valid log
is live in verify.py. Section numbers refer to FORMAT.md.
"""

from __future__ import annotations

import base64
import hashlib
import struct
from dataclasses import dataclass, field

FORMAT_VERSION = 1

# Section 3: event types.
READING = 0x01
BOOT = 0x02
DROP = 0x03
TAP = 0x04
CELL = 0x05
ARRIVE = 0x06
FULL = 0x07
BUTTON = 0x08
TYPE_NAMES = {
    READING: "READING",
    BOOT: "BOOT",
    DROP: "DROP",
    TAP: "TAP",
    CELL: "CELL",
    ARRIVE: "ARRIVE",
    FULL: "FULL",
    BUTTON: "BUTTON",
}

NO_TEMP = -0x8000  # 0x8000 as i16
NO_LIMIT = 0xFFFF

# Zephyr hwinfo RESET_* bits (zephyr/drivers/hwinfo.h).
RESET_PIN = 1 << 0
RESET_SOFTWARE = 1 << 1
RESET_BROWNOUT = 1 << 2
RESET_POR = 1 << 3
RESET_WATCHDOG = 1 << 4
RESET_CPU_LOCKUP = 1 << 8
RESET_NAMES = {
    0: "PIN",
    1: "SOFTWARE",
    2: "BROWNOUT",
    3: "POR",
    4: "WATCHDOG",
    5: "DEBUG",
    6: "SECURITY",
    7: "LOW_POWER_WAKE",
    8: "CPU_LOCKUP",
    9: "PARITY",
    10: "PLL",
    11: "CLOCK",
    12: "HARDWARE",
    13: "USER",
    14: "TEMPERATURE",
    15: "BOOTLOADER",
    16: "FLASH",
}

RECORD_LEN = 16
SEAL_LEN = 128
STATEMENT_LEN = 160
SIG_LEN = 64
PUBKEY_LEN = 65


class FormatError(ValueError):
    """Bytes that do not follow FORMAT.md."""


def sha256(b: bytes) -> bytes:
    return hashlib.sha256(b).digest()


def key_id_of(pubkey: bytes) -> bytes:
    """Section 1: first 8 bytes of SHA-256 of the 65-byte public key."""
    return sha256(pubkey)[:8]


def _text(b: bytes) -> str:
    return b.rstrip(b"\0").decode("utf-8", errors="replace")


def _pad(s: str | bytes, n: int) -> bytes:
    b = s.encode("utf-8") if isinstance(s, str) else s
    if len(b) > n:
        raise FormatError(f"text longer than {n} bytes")
    return b + b"\0" * (n - len(b))


# ---------------------------------------------------------------------------
# Section 2 and 3: the record


@dataclass
class Record:
    seq: int
    type: int
    t: int  # device time, microseconds
    data: bytes = b"\0" * 6

    # Typed views of `data`. They do not check reserved bytes; verify.py does.
    @property
    def temp(self) -> int:
        return struct.unpack_from("<h", self.data, 0)[0]

    @property
    def status(self) -> int:
        return self.data[2]

    @property
    def cause(self) -> int:
        return struct.unpack_from("<I", self.data, 0)[0]

    @property
    def ff_src(self) -> int:
        return self.data[0]

    @property
    def millivolts(self) -> int:
        return struct.unpack_from("<H", self.data, 0)[0]

    @property
    def phone_ms(self) -> int:
        return int.from_bytes(self.data, "little")

    def pack(self) -> bytes:
        if not 0 < self.seq < 0xFFFFFF:
            raise FormatError("seq out of range")
        if len(self.data) != 6:
            raise FormatError("data must be 6 bytes")
        return (
            self.seq.to_bytes(3, "little")
            + bytes([self.type])
            + self.t.to_bytes(6, "little")
            + self.data
        )

    @classmethod
    def parse(cls, b: bytes) -> "Record":
        if len(b) != RECORD_LEN:
            raise FormatError("record must be 16 bytes")
        return cls(
            seq=int.from_bytes(b[0:3], "little"),
            type=b[3],
            t=int.from_bytes(b[4:10], "little"),
            data=bytes(b[10:16]),
        )

    # Constructors for each type.
    @classmethod
    def reading(cls, seq: int, t: int, temp: int | None, status: int = 0) -> "Record":
        if temp is None or status != 0:
            temp = NO_TEMP
        return cls(seq, READING, t, struct.pack("<hB3x", temp, status))

    @classmethod
    def boot(cls, seq: int, t: int, cause: int) -> "Record":
        return cls(seq, BOOT, t, struct.pack("<I2x", cause))

    @classmethod
    def drop(cls, seq: int, t: int, ff_src: int) -> "Record":
        return cls(seq, DROP, t, struct.pack("<B5x", ff_src))

    @classmethod
    def tap(cls, seq: int, t: int) -> "Record":
        return cls(seq, TAP, t, bytes(6))

    @classmethod
    def cell(cls, seq: int, t: int, millivolts: int) -> "Record":
        return cls(seq, CELL, t, struct.pack("<H4x", millivolts))

    @classmethod
    def arrive(cls, seq: int, t: int, phone_ms: int) -> "Record":
        return cls(seq, ARRIVE, t, phone_ms.to_bytes(6, "little"))

    @classmethod
    def button(cls, seq: int, t: int) -> "Record":
        return cls(seq, BUTTON, t, bytes(6))

    @classmethod
    def full(cls, seq: int, t: int) -> "Record":
        return cls(seq, FULL, t, bytes(6))


def reserved_ok(r: Record) -> bool:
    """Section 3: unused bytes of `data` are zero, and READING is consistent."""
    d = r.data
    if r.type == READING:
        if d[3:] != b"\0\0\0" or r.status > 2:
            return False
        # temp is 0x8000 unless status is 0.
        return r.status == 0 or r.temp == NO_TEMP
    if r.type == BOOT:
        return d[4:] == b"\0\0"
    if r.type == DROP:
        return d[1:] == b"\0" * 5
    if r.type in (TAP, FULL, BUTTON):
        return d == b"\0" * 6
    if r.type == CELL:
        return d[2:] == b"\0" * 4
    if r.type == ARRIVE:
        return True
    return False


# ---------------------------------------------------------------------------
# Section 4: the seal record

_SEAL = struct.Struct("<4sBBH8s8s8sIIQQ16s32shhBBHHHHBB8s")
assert _SEAL.size == SEAL_LEN


@dataclass
class Seal:
    clock: int  # 0 RC, 1 crystal
    period_s: int
    device_id: bytes
    key_id: bytes
    fw_build: bytes
    fw_version: int
    capacity: int
    seal_phone_ms: int
    seal_t: int
    shipment_id: str
    note: str
    band_low: int
    band_high: int
    arm_mode: int = 0
    drop_rule: int = 0
    arm_delay_min: int = 0
    alarm_delay_min: int = 0
    single_limit_min: int = 0
    total_limit_min: int = NO_LIMIT
    ff_threshold: int = 0
    ff_duration: int = 0
    magic: bytes = b"CWSL"
    version: int = FORMAT_VERSION
    reserved: bytes = b"\0" * 8

    def pack(self) -> bytes:
        return _SEAL.pack(
            self.magic,
            self.version,
            self.clock,
            self.period_s,
            self.device_id,
            self.key_id,
            self.fw_build,
            self.fw_version,
            self.capacity,
            self.seal_phone_ms,
            self.seal_t,
            _pad(self.shipment_id, 16),
            _pad(self.note, 32),
            self.band_low,
            self.band_high,
            self.arm_mode,
            self.drop_rule,
            self.arm_delay_min,
            self.alarm_delay_min,
            self.single_limit_min,
            self.total_limit_min,
            self.ff_threshold,
            self.ff_duration,
            self.reserved,
        )

    @classmethod
    def parse(cls, b: bytes) -> "Seal":
        if len(b) != SEAL_LEN:
            raise FormatError("seal record must be 128 bytes")
        f = _SEAL.unpack(b)
        return cls(
            magic=f[0],
            version=f[1],
            clock=f[2],
            period_s=f[3],
            device_id=f[4],
            key_id=f[5],
            fw_build=f[6],
            fw_version=f[7],
            capacity=f[8],
            seal_phone_ms=f[9],
            seal_t=f[10],
            shipment_id=_text(f[11]),
            note=_text(f[12]),
            band_low=f[13],
            band_high=f[14],
            arm_mode=f[15],
            drop_rule=f[16],
            arm_delay_min=f[17],
            alarm_delay_min=f[18],
            single_limit_min=f[19],
            total_limit_min=f[20],
            ff_threshold=f[21],
            ff_duration=f[22],
            reserved=f[23],
        )


# ---------------------------------------------------------------------------
# Section 6: the signed statement

_STMT = struct.Struct("<4sBBBB8s8s16s32sI32sQ16sIIIIhhHHH2s")
assert _STMT.size == STATEMENT_LEN

KIND_TAP = 1
KIND_READOUT = 2

DEV_NOT_SEALED = 0
DEV_NOT_ARMED = 1
DEV_PASS_SO_FAR = 2
DEV_FAIL = 3

FLAG_ARRIVED = 1 << 0
FLAG_FULL = 1 << 1
FLAG_TIME_BREAK = 1 << 2
FLAG_NO_VALUE = 1 << 3
FLAG_DROP = 1 << 4
FLAGS_KNOWN = 0x1F


@dataclass
class Statement:
    kind: int
    verdict: int
    flags: int
    device_id: bytes
    key_id: bytes
    shipment_id: str
    h0: bytes
    n: int
    head: bytes
    t_sign: int
    nonce: bytes = b"\0" * 16
    readings: int = 0
    elapsed_s: int = 0
    out_s: int = 0
    longest_s: int = 0
    t_min: int = 0x7FFF
    t_max: int = NO_TEMP
    drops: int = 0
    boots: int = 0
    taps: int = 0
    magic: bytes = b"CWST"
    version: int = FORMAT_VERSION
    reserved: bytes = b"\0\0"

    def pack(self) -> bytes:
        return _STMT.pack(
            self.magic,
            self.version,
            self.kind,
            self.verdict,
            self.flags,
            self.device_id,
            self.key_id,
            _pad(self.shipment_id, 16),
            self.h0,
            self.n,
            self.head,
            self.t_sign,
            self.nonce,
            self.readings,
            self.elapsed_s,
            self.out_s,
            self.longest_s,
            self.t_min,
            self.t_max,
            self.drops,
            self.boots,
            self.taps,
            self.reserved,
        )

    @classmethod
    def parse(cls, b: bytes) -> "Statement":
        if len(b) != STATEMENT_LEN:
            raise FormatError("statement must be 160 bytes")
        f = _STMT.unpack(b)
        return cls(
            magic=f[0],
            version=f[1],
            kind=f[2],
            verdict=f[3],
            flags=f[4],
            device_id=f[5],
            key_id=f[6],
            shipment_id=_text(f[7]),
            h0=f[8],
            n=f[9],
            head=f[10],
            t_sign=f[11],
            nonce=f[12],
            readings=f[13],
            elapsed_s=f[14],
            out_s=f[15],
            longest_s=f[16],
            t_min=f[17],
            t_max=f[18],
            drops=f[19],
            boots=f[20],
            taps=f[21],
            reserved=f[22],
        )


# ---------------------------------------------------------------------------
# Section 7: the NFC link

LINK_TAG = "cw1"


def b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode("ascii")


def unb64u(s: str) -> bytes:
    if not all(c.isalnum() or c in "-_" for c in s):
        raise FormatError("not base64url")
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except Exception as e:  # binascii.Error
        raise FormatError("not base64url") from e


def make_link(base: str, m: bytes, sig: bytes, pubkey: bytes) -> str:
    """`base` is https://host/path, at most 64 characters after https://."""
    if not base.startswith("https://") or len(base) - 8 > 64:
        raise FormatError("link base must be https:// plus at most 64 characters")
    return f"{base}#{LINK_TAG}.{b64u(m)}.{b64u(sig)}.{b64u(pubkey)}"


def parse_link(url: str) -> tuple[bytes, bytes, bytes]:
    """Return (M, S, P) from a link, or raise FormatError."""
    _, sep, frag = url.partition("#")
    if not sep:
        raise FormatError("link has no fragment")
    parts = frag.split(".")
    if len(parts) != 4 or parts[0] != LINK_TAG:
        raise FormatError("fragment is not cw1.M.S.P")
    m, s, p = (unb64u(x) for x in parts[1:])
    if len(m) != STATEMENT_LEN or len(s) != SIG_LEN or len(p) != PUBKEY_LEN:
        raise FormatError("wrong field length in link")
    # Reject non-canonical base64url (trailing bits set), so one statement
    # has exactly one spelling.
    if b64u(m) != parts[1] or b64u(s) != parts[2] or b64u(p) != parts[3]:
        raise FormatError("non-canonical base64url in link")
    return m, s, p


# ---------------------------------------------------------------------------
# Section 12: the log file

FILE_MAGIC = b"CWLF"
FILE_HEADER_LEN = 8 + PUBKEY_LEN + STATEMENT_LEN + SIG_LEN + SEAL_LEN  # 425


@dataclass
class LogFile:
    pubkey: bytes
    statement: bytes  # raw M, 160 bytes
    signature: bytes  # raw r || s, 64 bytes
    seal: bytes  # raw seal record, 128 bytes
    records: list[bytes] = field(default_factory=list)  # raw 16-byte records

    def pack(self) -> bytes:
        return (
            FILE_MAGIC
            + bytes([FORMAT_VERSION, 0, 0, 0])
            + self.pubkey
            + self.statement
            + self.signature
            + self.seal
            + b"".join(self.records)
        )

    @classmethod
    def parse(cls, b: bytes) -> "LogFile":
        if len(b) < FILE_HEADER_LEN or b[0:4] != FILE_MAGIC:
            raise FormatError("not a Cold-witness log file")
        if b[4] != FORMAT_VERSION or b[5:8] != b"\0\0\0":
            raise FormatError("unknown log file version")
        if (len(b) - FILE_HEADER_LEN) % RECORD_LEN:
            raise FormatError("log file length is not header plus whole records")
        o = 8
        pubkey = b[o : o + PUBKEY_LEN]
        o += PUBKEY_LEN
        statement = b[o : o + STATEMENT_LEN]
        o += STATEMENT_LEN
        signature = b[o : o + SIG_LEN]
        o += SIG_LEN
        seal = b[o : o + SEAL_LEN]
        o += SEAL_LEN
        records = [b[i : i + RECORD_LEN] for i in range(o, len(b), RECORD_LEN)]
        return cls(pubkey, statement, signature, seal, records)
