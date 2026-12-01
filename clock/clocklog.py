#!/usr/bin/env python3
# Copyright (c) 2026 Cold-witness contributors
# SPDX-License-Identifier: MIT
"""PC logger for the clock-log firmware (firmware/clocklog).

Stamps every line from the board with the PC's time, and every minute or
so asks an NTP server what the time really is, so the fit does not rely on
the PC keeping its own clock right. Writes one CSV per run.

    python clocklog.py COM5                       # log the board
    python clocklog.py COM5 -o runs/local/rc-fridge.csv
    python clocklog.py --sim 37.5 --period 10     # no board: a fake one

Stop with Ctrl+C. Then: python clockfit.py <the csv>
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import os
import platform
import random
import socket
import struct
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path

FIELDS = ["kind", "mono_ns", "wall_ns", "grtc", "temp_mc", "reset",
          "ntp_ns", "delay_ns", "text"]
# kind: d data line, h header line, x other text from the board,
#       n NTP sample, e logger event (port lost, back), s start of run.

NTP_EPOCH = 2208988800  # seconds from 1900 to 1970

# Zephyr hwinfo RESET_CLOCK: the GRTC woke the chip from System OFF. In the
# crystal build every line has it; any other bit is a real reset.
RESET_CLOCK = 0x800


def real_reset(cause: int) -> bool:
    return bool(cause & ~RESET_CLOCK)


# --------------------------------------------------------------------------
# Lines from the board (firmware/clocklog/src/main.c)
# --------------------------------------------------------------------------

@dataclass
class Data:
    grtc: int
    temp_mc: int | None
    reset: int


def parse_line(line: str) -> Data | str | None:
    """A data line gives Data, a header line gives its text, else None."""
    line = line.strip()
    if line.startswith("#CWCLK"):
        return line
    if not line.startswith("CWCLK,"):
        return None
    parts = line.split(",")
    if len(parts) != 4:
        return None
    try:
        grtc = int(parts[1])
        temp = int(parts[2]) if parts[2] else None
        reset = int(parts[3], 16)
    except ValueError:
        return None
    return Data(grtc, temp, reset)


def parse_header(text: str) -> dict[str, str]:
    """'#CWCLK v=1 hz=1000000 ...' -> {'v': '1', 'hz': '1000000', ...}"""
    out = {}
    for tok in text.split()[1:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
    return out


# --------------------------------------------------------------------------
# NTP
# --------------------------------------------------------------------------

def ntp_query(addr, timeout: float = 3.0) -> tuple[int, int, int]:
    """One SNTP exchange. Returns (mono_mid_ns, server_mid_ns, delay_ns).

    server_mid_ns is the server's Unix time halfway through its handling
    of the request; mono_mid_ns is the PC's monotonic clock halfway
    between send and receive. Their pairing is what the fit uses.
    """
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        pkt = bytearray(48)
        pkt[0] = (0 << 6) | (4 << 3) | 3  # no leap warning, v4, client
        t1 = time.perf_counter_ns()
        s.sendto(pkt, addr)
        data, _ = s.recvfrom(512)
        t4 = time.perf_counter_ns()
    if len(data) < 48:
        raise OSError("short NTP reply")
    mode = data[0] & 7
    stratum = data[1]
    if mode != 4 or not 1 <= stratum <= 15:
        raise OSError(f"bad NTP reply (mode {mode}, stratum {stratum})")

    def ts(b: bytes) -> int:
        sec, frac = struct.unpack("!II", b)
        return (sec - NTP_EPOCH) * 10**9 + (frac * 10**9 >> 32)

    t2, t3 = ts(data[32:40]), ts(data[40:48])
    delay = (t4 - t1) - (t3 - t2)
    return (t1 + t4) // 2, (t2 + t3) // 2, delay


def resolve(host: str):
    return socket.getaddrinfo(host, 123, socket.AF_INET, socket.SOCK_DGRAM)[0][4]


# --------------------------------------------------------------------------
# A fake board, for runs without hardware
# --------------------------------------------------------------------------

def sim_device(ppm: float, period: float, hz: int = 1_000_000,
               jitter_ms: float = 16.0, seed: int | None = None):
    """Yields lines in real time, like the board would.

    Its clock runs ppm fast against this PC's monotonic clock, which is
    the sim's idea of true time. Each line arrives 0 to jitter_ms late,
    as an FTDI cable's latency timer makes it.
    """
    rng = random.Random(seed)
    yield f"#CWCLK v=1 hz={hz} src=sim sleep=sim period={period:g} board=sim"
    t0 = time.perf_counter_ns()
    grtc0 = rng.randrange(10**6, 10**9)
    temp = 22000.0
    k = 0
    while True:
        target = t0 + round(k * period * 1e9)
        wait = (target - time.perf_counter_ns()) / 1e9
        if wait > 0:
            time.sleep(wait)
        elapsed = target - t0
        grtc = grtc0 + round(elapsed * (1 + ppm * 1e-6) * hz / 1e9)
        temp += rng.gauss(0, 50)
        temp_q = int(round(temp / 250) * 250)
        time.sleep(rng.uniform(0, jitter_ms) / 1000)
        yield f"CWCLK,{grtc},{temp_q},{8 if k == 0 else 0:x}"
        k += 1


# --------------------------------------------------------------------------
# Logger
# --------------------------------------------------------------------------

class Log:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.f = open(path, "w", newline="", encoding="utf-8")
        self.w = csv.DictWriter(self.f, FIELDS, lineterminator="\n")
        self.w.writeheader()
        self.lock = threading.Lock()

    def row(self, kind: str, mono_ns: int, **kw) -> None:
        with self.lock:
            self.w.writerow({"kind": kind, "mono_ns": mono_ns,
                             "wall_ns": time.time_ns(), **kw})
            self.f.flush()

    def close(self) -> None:
        self.f.close()


def ntp_loop(log: Log, host: str, every: float, stop: threading.Event,
             status: dict) -> None:
    addr, fails = None, 0
    while not stop.is_set():
        try:
            if addr is None:
                addr = resolve(host)
            mono, server, delay = ntp_query(addr)
            log.row("n", mono, ntp_ns=server, delay_ns=delay,
                    text=f"{host} {addr[0]}")
            status["ntp"] = (server - (time.time_ns() - (time.perf_counter_ns() - mono)), delay)
            fails = 0
        except OSError as e:
            fails += 1
            log.row("e", time.perf_counter_ns(), text=f"ntp {host}: {e}")
            if fails >= 3:
                addr = None  # look the name up again
        stop.wait(every)


def serial_lines(port: str, baud: int, log: Log, stop: threading.Event):
    """Yields (mono_ns, line). Survives the cable being pulled."""
    import serial  # pyserial

    buf = b""
    ser = None
    while not stop.is_set():
        if ser is None:
            try:
                ser = serial.Serial(port, baud, timeout=0.2)
                log.row("e", time.perf_counter_ns(), text=f"opened {port}")
                buf = b""
            except serial.SerialException as e:
                log.row("e", time.perf_counter_ns(), text=f"open {port}: {e}")
                stop.wait(2)
                continue
        try:
            chunk = ser.read(ser.in_waiting or 1)
        except serial.SerialException as e:
            log.row("e", time.perf_counter_ns(), text=f"lost {port}: {e}")
            ser.close()
            ser = None
            continue
        if not chunk:
            continue
        now = time.perf_counter_ns()
        buf += chunk
        while b"\n" in buf:
            raw, buf = buf.split(b"\n", 1)
            yield now, raw.decode("ascii", "replace").rstrip("\r")
    if ser is not None:
        ser.close()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("port", nargs="?", help="serial port, e.g. COM5")
    ap.add_argument("-o", "--out", type=Path,
                    help="CSV to write (default runs/local/clock-<time>.csv)")
    ap.add_argument("--baud", type=int, default=115200)
    ap.add_argument("--ntp", default="pool.ntp.org",
                    help="NTP server, or 'off' (default pool.ntp.org)")
    ap.add_argument("--ntp-every", type=float, default=64,
                    help="seconds between NTP checks (default 64, the "
                         "pool's shortest polite interval)")
    ap.add_argument("--sim", type=float, metavar="PPM",
                    help="no board: a fake one whose clock runs PPM fast")
    ap.add_argument("--period", type=float, default=60,
                    help="the fake board's seconds between lines")
    ap.add_argument("--hours", type=float, help="stop after this long")
    a = ap.parse_args(argv)
    if (a.port is None) == (a.sim is None):
        ap.error("give a serial port, or --sim PPM")

    if a.out is None:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        a.out = Path(__file__).resolve().parent.parent / "runs" / "local" / f"clock-{stamp}.csv"
    log = Log(a.out)
    src = f"sim {a.sim} ppm, {a.period:g} s" if a.port is None else f"{a.port} {a.baud}"
    log.row("s", time.perf_counter_ns(),
            text=f"clocklog.py {src}; ntp {a.ntp}; python {platform.python_version()}"
                 f" on {platform.system()} {platform.release()}")
    print(f"Writing {a.out}")

    stop = threading.Event()
    status: dict = {}
    if a.ntp != "off":
        threading.Thread(target=ntp_loop, args=(log, a.ntp, a.ntp_every, stop, status),
                         daemon=True).start()

    lines = (serial_lines(a.port, a.baud, log, stop) if a.sim is None else
             ((time.perf_counter_ns(), ln) for ln in sim_device(a.sim, a.period)))
    end = None if a.hours is None else time.perf_counter_ns() + int(a.hours * 3600e9)
    first = None
    n = 0
    try:
        for mono, line in lines:
            p = parse_line(line)
            if isinstance(p, Data):
                log.row("d", mono, grtc=p.grtc, temp_mc="" if p.temp_mc is None else p.temp_mc,
                        reset=f"{p.reset:x}", text=line)
                n += 1
                first = first or (mono, p.grtc)
                hrs = (mono - first[0]) / 3600e9
                ntp = status.get("ntp")
                ntp_s = f"  PC clock {ntp[0] / 1e6:+.1f} ms off NTP" if ntp else ""
                temp = "" if p.temp_mc is None else f"  {p.temp_mc / 1000:.2f} C"
                print(f"{n:6d}  {hrs:7.3f} h  grtc {p.grtc}{temp}"
                      f"{'  reset ' + format(p.reset, 'x') if real_reset(p.reset) else ''}{ntp_s}",
                      flush=True)
            elif isinstance(p, str):
                log.row("h", mono, text=line)
                print(line, flush=True)
            elif line.strip():
                log.row("x", mono, text=line)
                print(f"  ({line})", flush=True)
            if end is not None and mono >= end:
                break
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        log.row("e", time.perf_counter_ns(), text="stopped")
        log.close()
    print(f"{n} lines in {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
