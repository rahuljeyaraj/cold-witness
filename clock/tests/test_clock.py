# Copyright (c) 2026 Cold-witness contributors
# SPDX-License-Identifier: MIT
"""Tests for the PC clock logger and the fit, on made-up runs."""

import csv
import random

import pytest

import clockfit
from clocklog import FIELDS, Data, parse_header, parse_line

HZ = 1_000_000


def test_parse_data_line():
    assert parse_line("CWCLK,123456789,21750,800\r\n") == Data(123456789, 21750, 0x800)
    assert parse_line("CWCLK,5,,0") == Data(5, None, 0)
    assert parse_line("CWCLK,5,-4250,8") == Data(5, -4250, 8)


def test_parse_rejects_junk():
    for bad in ["", "hello", "CWCLK,", "CWCLK,1,2", "CWCLK,x,1,0", "CWCLK,1,2,zz",
                "CWCLK,1,2,3,4"]:
        assert parse_line(bad) is None


def test_parse_header():
    h = "#CWCLK v=1 hz=1000000 src=lfxo sleep=off period=60 board=ophelia4ev/nrf54l15/cpuapp"
    assert parse_line(h) == h
    assert parse_header(h) == {"v": "1", "hz": "1000000", "src": "lfxo", "sleep": "off",
                               "period": "60", "board": "ophelia4ev/nrf54l15/cpuapp"}


def write_run(path, dev_ppm, pc_ppm, hours=24, period=60, ntp_every=300,
              jitter_s=0.0, restart_at=None, temps=None, seed=1, reset=lambda k: "0"):
    """A made-up run. True time t; the PC's monotonic clock reads
    t * (1 + pc_ppm); the board's GRTC reads t * (1 + dev_ppm), from a
    fresh count after restart_at hours if given."""
    rng = random.Random(seed)
    pc = 1 + pc_ppm * 1e-6
    dev = 1 + dev_ppm * 1e-6
    mono0, unix0, grtc0 = 5_000_000_000_000, 1_796_000_000 * 10**9, 123_456_789
    rows = [{"kind": "h", "mono_ns": mono0, "wall_ns": unix0,
             "text": f"#CWCLK v=1 hz={HZ} src=lfxo sleep=off period={period} board=test"}]
    n = int(hours * 3600 / period)
    for k in range(n + 1):
        t = k * period
        if restart_at is not None and t >= restart_at * 3600:
            base, t_dev = 1000, t - restart_at * 3600
        else:
            base, t_dev = grtc0, t
        late = rng.uniform(0, jitter_s)
        temp = "" if temps is None else temps(t)
        rows.append({"kind": "d", "mono_ns": mono0 + round((t + late) * pc * 1e9),
                     "wall_ns": 0, "grtc": base + round(t_dev * dev * HZ),
                     "temp_mc": temp, "reset": reset(k)})
    for t in range(0, int(hours * 3600) + 1, ntp_every):
        delay = rng.choice([0.02, 0.025, 0.2])  # some slow exchanges
        rows.append({"kind": "n", "mono_ns": mono0 + round(t * pc * 1e9), "wall_ns": 0,
                     "ntp_ns": unix0 + round(t * 1e9), "delay_ns": round(delay * 1e9)})
    rows.sort(key=lambda r: r["mono_ns"])
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return path


def test_rate_with_ntp_removes_pc_error(tmp_path):
    r = clockfit.analyse(clockfit.load(write_run(tmp_path / "a.csv", 37.5, -12.0)))
    assert r["true_time"] == "ntp"
    assert r["ppm"] == pytest.approx(37.5, abs=1e-3)
    assert r["pc_clock_ppm"] == pytest.approx(-12.0, abs=1e-3)
    assert r["seconds_per_day"] == pytest.approx(37.5e-6 * 86400, rel=1e-4)
    assert r["segments"] == 1


def test_rate_without_ntp_is_against_the_pc(tmp_path):
    r = clockfit.analyse(clockfit.load(write_run(tmp_path / "a.csv", 37.5, -12.0)),
                         use_ntp=False)
    assert r["true_time"] == "pc_monotonic"
    # Board against PC: (1 + 37.5e-6) / (1 - 12e-6) - 1
    assert r["ppm"] == pytest.approx(49.5006, abs=1e-3)


def test_jitter_averages_out(tmp_path):
    p = write_run(tmp_path / "a.csv", -150.0, 3.0, jitter_s=0.016)
    r = clockfit.analyse(clockfit.load(p))
    assert r["ppm"] == pytest.approx(-150.0, abs=0.05)
    assert 3 < r["residual_rms_ms"] < 6  # uniform 0..16 ms: 4.6 ms rms


def test_grtc_restart_splits_segments(tmp_path):
    p = write_run(tmp_path / "a.csv", 20.0, 0.0, restart_at=10)
    r = clockfit.analyse(clockfit.load(p))
    assert r["segments"] == 2
    assert r["ppm"] == pytest.approx(20.0, abs=1e-3)


def test_grtc_wakes_are_not_resets(tmp_path):
    # Crystal build: every line carries 800 (GRTC wake). A pin reset at
    # line 100 (1) and a power-on at line 0 (8) are real.
    causes = {0: "8", 100: "801"}
    p = write_run(tmp_path / "a.csv", 5.0, 0.0, hours=4,
                  reset=lambda k: causes.get(k, "800"))
    r = clockfit.analyse(clockfit.load(p))
    assert r["resets"] == [{"line": 0, "cause": "8"}, {"line": 100, "cause": "801"}]


def test_rate_against_temperature(tmp_path):
    # Temperature ramps 25 C to 5 C; the board's rate follows it. The fit
    # sees an average rate and the window rates show the slope.
    import math

    def temps(t):
        return round((25 - 20 * t / 86400) * 1000)

    p = write_run(tmp_path / "a.csv", 0.0, 0.0, temps=temps)
    # Rewrite GRTC so the rate is -1 ppm per degree below 25 C.
    rows = list(csv.DictReader(open(p, newline="", encoding="utf-8")))
    acc, last_t = 0.0, None
    for r in rows:
        if r["kind"] != "d":
            continue
        t = (int(r["mono_ns"]) - 5_000_000_000_000) / 1e9
        if last_t is not None:
            temp = int(r["temp_mc"]) / 1000
            acc += (t - last_t) * (1 + (temp - 25) * 1e-6)
        else:
            acc = 0.0
        last_t = t
        r["grtc"] = str(123_456_789 + math.floor(acc * HZ))
    with open(p, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    r = clockfit.analyse(clockfit.load(p))
    assert r["ppm"] == pytest.approx(-10.0, abs=0.1)
    assert r["ppm_per_degree"] == pytest.approx(1.0, abs=0.05)


def test_plot_and_json(tmp_path):
    a = write_run(tmp_path / "a.csv", 37.5, -12.0, hours=6)
    b = write_run(tmp_path / "b.csv", -80.0, -12.0, hours=6, seed=2)
    out = tmp_path / "fit.png"
    js = tmp_path / "fit.json"
    assert clockfit.main([str(a), str(b), "--plot", str(out), "--json", str(js)]) == 0
    assert out.stat().st_size > 10_000
    assert b"\r" not in js.read_bytes()
    assert '"ppm"' in js.read_text()
