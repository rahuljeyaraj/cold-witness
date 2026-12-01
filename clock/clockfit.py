#!/usr/bin/env python3
# Copyright (c) 2026 Cold-witness contributors
# SPDX-License-Identifier: MIT
"""Fit a clock's rate from clocklog.py runs.

    python clockfit.py runs/local/clock-20261201-220000.csv
    python clockfit.py rc-room.csv rc-fridge.csv --plot rc.png --json rc.json

For each run: the board's clock error against true time is fitted with a
straight line. The slope is the rate error in ppm (positive: the board's
clock runs fast) and seconds a day. True time comes from the NTP checks
in the run, which also give the PC clock's own error; with --no-ntp, or
too few checks, the PC's monotonic clock is taken as true.

If the GRTC count goes backwards (it restarted), the run is split into
segments that share one rate but have their own offset.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from clocklog import parse_header, real_reset

# Fixed categorical order (one hue per run, never cycled past eight).
COLOURS = ["#257de0", "#f47230", "#00b894", "#f2a600",
           "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]


@dataclass
class Run:
    path: Path
    header: dict = field(default_factory=dict)
    mono: np.ndarray = None      # ns, int64, data lines
    grtc: np.ndarray = None      # counts, int64
    temp: np.ndarray = None      # degrees C, float (nan if none)
    reset: list = field(default_factory=list)   # (index, cause), GRTC wakes left out
    ntp_mono: np.ndarray = None  # ns
    ntp_true: np.ndarray = None  # ns, Unix
    ntp_delay: np.ndarray = None  # ns
    events: list = field(default_factory=list)


def load(path: Path) -> Run:
    run = Run(Path(path))
    mono, grtc, temp = [], [], []
    nm, nt, nd = [], [], []
    with open(path, newline="", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            k = r["kind"]
            if k == "d":
                if r["reset"] and real_reset(int(r["reset"], 16)):
                    run.reset.append((len(mono), int(r["reset"], 16)))
                mono.append(int(r["mono_ns"]))
                grtc.append(int(r["grtc"]))
                temp.append(int(r["temp_mc"]) / 1000 if r["temp_mc"] else np.nan)
            elif k == "h":
                run.header = parse_header(r["text"])
            elif k == "n":
                nm.append(int(r["mono_ns"]))
                nt.append(int(r["ntp_ns"]))
                nd.append(int(r["delay_ns"]))
            elif k == "e":
                run.events.append(r["text"])
    run.mono = np.array(mono, dtype=np.int64)
    run.grtc = np.array(grtc, dtype=np.int64)
    run.temp = np.array(temp, dtype=float)
    run.ntp_mono = np.array(nm, dtype=np.int64)
    run.ntp_true = np.array(nt, dtype=np.int64)
    run.ntp_delay = np.array(nd, dtype=np.int64)
    return run


def pc_to_true(run: Run, use_ntp: bool = True):
    """Returns (f, info): f maps PC monotonic ns to true seconds after the
    first data line; info describes how."""
    ref = run.mono[0]
    if use_ntp and len(run.ntp_mono) >= 3:
        # Keep the quicker half of the exchanges: a slow one is a queued
        # packet, and its time is less sure.
        keep = run.ntp_delay <= np.median(run.ntp_delay)
        x = (run.ntp_mono[keep] - ref) / 1e9
        y = (run.ntp_true[keep] - run.ntp_true[keep][0]) / 1e9 - x  # NTP minus PC, s
        if len(x) >= 3 and np.ptp(x) > 0:
            r, c = np.polyfit(x, y, 1)
            resid = y - (c + r * x)
            info = {
                "true_time": "ntp",
                "ntp_samples": int(len(run.ntp_mono)),
                "ntp_kept": int(keep.sum()),
                "ntp_delay_ms_median": float(np.median(run.ntp_delay) / 1e6),
                # PC fast means NTP gains less than the PC: r < 0.
                "pc_clock_ppm": float(-r * 1e6),
                "pc_vs_ntp_rms_ms": float(np.sqrt(np.mean(resid**2)) * 1e3),
            }
            return (lambda m: ((m - ref) / 1e9) * (1 + r)), info
    return (lambda m: (m - ref) / 1e9), {"true_time": "pc_monotonic",
                                         "ntp_samples": int(len(run.ntp_mono))}


def segments(grtc: np.ndarray) -> np.ndarray:
    """Segment number for each point; a new one where the count goes back."""
    seg = np.zeros(len(grtc), dtype=int)
    if len(grtc) > 1:
        seg[1:] = np.cumsum(np.diff(grtc) <= 0)
    return seg


def fit_rate(t: np.ndarray, dev: np.ndarray, seg: np.ndarray):
    """err = dev - t = offset[seg] + rate * t. Returns rate, its standard
    error, the per-point error with each segment's offset removed, and the
    residuals."""
    err = dev - t
    nseg = int(seg.max()) + 1
    X = np.zeros((len(t), nseg + 1))
    X[np.arange(len(t)), seg] = 1
    X[:, -1] = t
    beta, *_ = np.linalg.lstsq(X, err, rcond=None)
    resid = err - X @ beta
    dof = len(t) - X.shape[1]
    if dof > 0:
        s2 = resid @ resid / dof
        se = float(np.sqrt(s2 * np.linalg.inv(X.T @ X)[-1, -1]))
    else:
        se = float("nan")
    return float(beta[-1]), se, err - beta[seg], resid


def window_rates(t, err, temp, seg, minutes: float):
    """Rate (ppm) and mean temperature in windows of the given length,
    half overlapping, inside one segment, with at least 5 points."""
    out = []
    w = minutes * 60
    start = t[0]
    while start + w <= t[-1] + 1e-9:
        m = (t >= start) & (t < start + w)
        if (m.sum() >= 5 and len(set(seg[m])) == 1 and np.ptp(t[m]) > 0
                and not np.all(np.isnan(temp[m]))):
            slope = np.polyfit(t[m], err[m], 1)[0]
            out.append((float(np.nanmean(temp[m])), float(slope * 1e6)))
        start += w / 2
    return out


def analyse(run: Run, use_ntp: bool = True, window_min: float = 60) -> dict:
    if len(run.mono) < 3:
        raise ValueError(f"{run.path}: fewer than 3 data lines")
    hz = int(run.header.get("hz", 1_000_000))
    f, info = pc_to_true(run, use_ntp)
    t = f(run.mono)
    seg = segments(run.grtc)
    dev = np.empty(len(t))
    for s in range(int(seg.max()) + 1):
        m = seg == s
        dev[m] = (run.grtc[m] - run.grtc[m][0]) / hz + t[m][0]
    rate, se, err, resid = fit_rate(t, dev, seg)
    win = window_rates(t, err, run.temp, seg, window_min)
    out = {
        "file": run.path.name,
        "board": run.header.get("board"),
        "grtc_source": run.header.get("src"),
        "sleep": run.header.get("sleep"),
        "hz": hz,
        "points": int(len(t)),
        "hours": float((t[-1] - t[0]) / 3600),
        "segments": int(seg.max()) + 1,
        "ppm": rate * 1e6,
        "ppm_se": se * 1e6,
        "seconds_per_day": rate * 86400,
        "residual_rms_ms": float(np.sqrt(np.mean(resid**2)) * 1e3),
        "residual_max_ms": float(np.max(np.abs(resid)) * 1e3),
        "resets": [{"line": i, "cause": f"{c:x}"} for i, c in run.reset],
        **info,
    }
    if not np.all(np.isnan(run.temp)):
        out.update(temp_min=float(np.nanmin(run.temp)), temp_mean=float(np.nanmean(run.temp)),
                   temp_max=float(np.nanmax(run.temp)))
    if len(win) >= 3 and np.ptp([w[0] for w in win]) >= 2:
        k, c = np.polyfit([w[0] for w in win], [w[1] for w in win], 1)
        out["ppm_per_degree"] = float(k)
    out["_plot"] = {"t": t, "err": err, "resid": resid, "temp": run.temp, "win": win}
    return out


def say(r: dict) -> str:
    fast = "fast" if r["ppm"] >= 0 else "slow"
    lines = [
        f"{r['file']}: {r.get('board')}, GRTC on {r.get('grtc_source')}, sleep {r.get('sleep')}",
        f"  {r['points']} points over {r['hours']:.2f} h, {r['segments']} segment(s)",
        f"  rate {r['ppm']:+.3f} ppm (+-{r['ppm_se']:.3f}), {abs(r['seconds_per_day']):.3f} s a day {fast}",
        f"  scatter about the line: {r['residual_rms_ms']:.2f} ms rms, {r['residual_max_ms']:.2f} ms worst",
    ]
    if r["true_time"] == "ntp":
        pc = "fast" if r["pc_clock_ppm"] >= 0 else "slow"
        lines.append(f"  true time from NTP ({r['ntp_kept']} of {r['ntp_samples']} checks, "
                     f"median delay {r['ntp_delay_ms_median']:.0f} ms); PC clock "
                     f"{abs(r['pc_clock_ppm']):.2f} ppm {pc}, {r['pc_vs_ntp_rms_ms']:.1f} ms rms")
    else:
        lines.append("  true time: the PC's own clock (no NTP), so the PC's error is in this figure")
    if "temp_mean" in r:
        lines.append(f"  die temperature {r['temp_min']:.2f} to {r['temp_max']:.2f} C, "
                     f"mean {r['temp_mean']:.2f}")
    if "ppm_per_degree" in r:
        lines.append(f"  rate against temperature: {r['ppm_per_degree']:+.3f} ppm per degree")
    if r["resets"]:
        lines.append("  resets: " + ", ".join(f"line {x['line']} cause {x['cause']}"
                                              for x in r["resets"]))
    return "\n".join(lines)


def plot(results: list[dict], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(4, 1, figsize=(9, 11), constrained_layout=True)
    for i, r in enumerate(results[:len(COLOURS)]):
        p, col = r["_plot"], COLOURS[i]
        h = p["t"] / 3600
        label = f"{r['file']}  {r['ppm']:+.2f} ppm"
        ax[0].plot(h, p["err"] * 1e3, ".", ms=3, color=col, label=label)
        ax[0].plot(h, r["ppm"] * 1e-6 * p["t"] * 1e3, "-", lw=1, color=col, alpha=0.6)
        ax[1].plot(h, p["resid"] * 1e3, ".", ms=3, color=col)
        ax[2].plot(h, p["temp"], "-", lw=2, color=col)
        if p["win"]:
            tw, rw = zip(*p["win"])
            ax[3].plot(tw, rw, "o", ms=5, color=col, mec="white", mew=1)
    ax[0].set_ylabel("clock error (ms)")
    ax[0].set_title("Board clock against true time")
    ax[1].set_ylabel("scatter about the line (ms)")
    ax[2].set_ylabel("die temperature (C)")
    for a in ax[:3]:
        a.set_xlabel("hours")
    ax[3].set_xlabel("die temperature (C)")
    ax[3].set_ylabel("rate in each window (ppm)")
    ax[3].set_title("Rate against temperature")
    if len(results) > 1:
        ax[0].legend(frameon=False, fontsize=8)
    else:
        ax[0].set_title(f"Board clock against true time: {results[0]['ppm']:+.2f} ppm")
    for a in ax:
        a.grid(True, color="#e6e6e6", lw=0.8)
        a.set_axisbelow(True)
        for s in ("top", "right"):
            a.spines[s].set_visible(False)
    fig.savefig(path, dpi=120)
    plt.close(fig)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv", nargs="+", type=Path)
    ap.add_argument("--no-ntp", action="store_true", help="take the PC clock as true")
    ap.add_argument("--window", type=float, default=60,
                    help="minutes per window for rate against temperature (default 60)")
    ap.add_argument("--plot", type=Path, help="write a PNG")
    ap.add_argument("--json", type=Path, help="write the figures as JSON")
    a = ap.parse_args(argv)

    results = [analyse(load(p), not a.no_ntp, a.window) for p in a.csv]
    print("\n\n".join(say(r) for r in results))
    if a.plot:
        plot(results, a.plot)
        print(f"\nPlot: {a.plot}")
    if a.json:
        clean = [{k: v for k, v in r.items() if k != "_plot"} for r in results]
        a.json.write_text(json.dumps(clean, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"JSON: {a.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
