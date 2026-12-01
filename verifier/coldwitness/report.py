"""Text report and JSON summary for a verified log (FORMAT.md 10.4)."""

from __future__ import annotations

import datetime as _dt

from . import fmt
from .verify import INVALID, LinkReport, Report


def when(ms: float | None) -> str:
    if ms is None:
        return "time unknown"
    d = _dt.datetime.fromtimestamp(ms / 1000, tz=_dt.timezone.utc)
    return d.strftime("%Y-%m-%d %H:%M:%S UTC")


def c(v: float | int | None) -> str:
    """0.01 °C units to text."""
    return "none" if v is None else f"{v / 100:.2f} °C"


def mins(s: float) -> str:
    return f"{s / 60:.1f} min"


def _limit(v: int) -> str:
    return "none" if v == fmt.NO_LIMIT else f"{v} min"


ARM_TEXT = {
    0: "at sealing",
    1: "at the first reading inside the band",
    2: "{d} min after sealing",
    3: "at the first reading inside the band, or {d} min after sealing, whichever is first",
}


def text(rep: Report) -> str:
    out: list[str] = []
    w = out.append
    w(f"VERDICT: {rep.verdict}")
    if rep.verdict == INVALID:
        w("")
        w("The log failed its integrity check. Nothing in it can be trusted.")
        for r in rep.invalid_reasons:
            w(f"  - {r}")
        return "\n".join(out) + "\n"

    s, m, j = rep.seal, rep.statement, rep.judgement
    for r in j.fail_reasons:
        w(f"  fail: {r}")
    for r in j.incomplete_reasons:
        w(f"  incomplete: {r}")
    w("")
    w(f"Out of band (counted): {mins(j.out_s)}")
    if j.longest:
        e = j.longest
        w(f"Longest excursion:     {mins(e.duration_s)}, {when(e.start_ms)} to {when(e.end_ms)}")
    if j.peak:
        w(f"Peak:                  {c(j.peak[0])} at {when(j.peak[2])} (record {j.peak[1]})")
    w(f"Min / max / average:   {c(j.t_min)} / {c(j.t_max)} / {c(j.t_avg)}")
    if j.mkt is not None:
        w(f"Mean kinetic temp:     {j.mkt:.2f} °C  (ΔH/R 10000 K, {j.n_judged_readings} readings)")
    others = [e for e in j.excursions if not e.counted]
    if others:
        w(f"Short excursions not counted (under {s.alarm_delay_min} min): {len(others)}")
    w("")
    if j.anchored:
        w(f"Device clock error this trip: {j.rate_error_ppm:+.2f} ppm "
          f"({j.rate_error_ppm * 86400e-6:+.3f} s a day). Times corrected by the two anchors.")
    elif j.rate_error_ppm is not None:
        w(f"Device clock error {j.rate_error_ppm:+.2f} ppm, not applied.")
    elif j.time_breaks and j.arrive_seq is not None:
        w("Times are at the nominal rate, uncorrected: before the break counted from the "
          "seal, after it counted back from the arrival.")
    else:
        w("Times are uncorrected device time (no usable arrival anchor).")
    if j.time_breaks:
        w(f"Time breaks (power lost) before record {', '.join(map(str, j.time_breaks))}: "
          "the length of each gap is unknown.")
    if j.nodata:
        w(f"No data while armed: {mins(j.nodata_s)} in {len(j.nodata)} stretch(es)")
        for x in j.nodata:
            dur = "unknown" if x.duration_s is None else mins(x.duration_s)
            w(f"  {when(x.start_ms)} to {when(x.end_ms)}, {dur}")
    w(f"Armed: {when(j.armed_ms) if j.armed else 'never'}")
    w("")
    w("Events:")
    shown = [e for e in j.events if e.type != "CELL"]
    for e in shown:
        tail = "" if e.judged else "  (after the judged span)"
        w(f"  {e.seq:>6}  {e.type:<7} {when(e.real_ms)}  {e.detail}{tail}")
    cells = [e for e in j.events if e.type == "CELL"]
    if cells:
        w(f"  Cell: {cells[0].detail} first, {cells[-1].detail} last, {len(cells)} readings")
    if j.after_span:
        w(f"  {j.after_span} record(s) after the last arrival are shown, not judged.")
    w("")
    w("Trip:")
    w(f"  Shipment {s.shipment_id!r}  note {s.note!r}")
    w(f"  Sealed {when(s.seal_phone_ms)}, sample every {s.period_s} s, "
      f"{'crystal' if s.clock else 'RC'} clock")
    w(f"  Band {c(s.band_low)} to {c(s.band_high)}; armed "
      + ARM_TEXT[s.arm_mode].format(d=s.arm_delay_min))
    counts = ("every excursion counts" if s.alarm_delay_min == 0
              else f"excursions count from {s.alarm_delay_min} min")
    w(f"  {counts[0].upper() + counts[1:]}; single limit {_limit(s.single_limit_min)}; "
      f"total limit {_limit(s.total_limit_min)} (0 means any counted excursion fails); "
      f"drops {'fail' if s.drop_rule else 'reported only'}")
    w(f"  {rep.n} records, chain head {rep.head.hex()[:16]}...")
    w("")
    w("Signature:")
    known = {None: "no known keys given", True: "KNOWN", False: "NOT known to this reader"}
    w(f"  Valid. Key ID {rep.key_id.hex()} ({known[rep.key_known]}), device {s.device_id.hex()}")
    kind = {1: "NFC tap", 2: "Bluetooth read-out"}[m.kind]
    w(f"  Statement: {kind}, signed at device time {m.t_sign} µs")
    if rep.nonce_match is not None:
        w(f"  Nonce {'matches the one this reader sent' if rep.nonce_match else 'is NOT the one this reader sent: the statement may be old'}")
    if rep.device_agrees:
        w("  The device's own summary differs:")
        for d in rep.device_agrees:
            w(f"    {d}")
    return "\n".join(out) + "\n"


def summary(rep: Report) -> dict:
    """Numbers another verifier must reproduce (vectors/*.json)."""
    if rep.verdict == INVALID:
        return {"verdict": INVALID}
    j = rep.judgement
    r3 = lambda v: None if v is None else round(v, 3)  # noqa: E731
    return {
        "verdict": rep.verdict,
        "fail_reasons": len(j.fail_reasons),
        "incomplete_reasons": len(j.incomplete_reasons),
        "n": rep.n,
        "head": rep.head.hex(),
        "key_id": rep.key_id.hex(),
        "anchored": j.anchored,
        "rate_error_ppm": r3(j.rate_error_ppm),
        "time_breaks": j.time_breaks,
        "armed_seq": j.armed_seq,
        "out_s": r3(j.out_s),
        "longest_s": r3(j.longest.duration_s) if j.longest else 0,
        "excursions": len(j.excursions),
        "counted_excursions": sum(e.counted for e in j.excursions),
        "peak": j.peak[0] if j.peak else None,
        "t_min": j.t_min,
        "t_max": j.t_max,
        "t_avg": r3(j.t_avg),
        "mkt_c": r3(j.mkt),
        "nodata_s": r3(j.nodata_s),
        "drops": sum(e.type == "DROP" for e in j.events),
        "boots": sum(e.type == "BOOT" for e in j.events),
        "taps": sum(e.type == "TAP" for e in j.events),
        "buttons": sum(e.type == "BUTTON" for e in j.events),
    }


def link_text(rep: LinkReport) -> str:
    if not rep.valid:
        return "SIGNATURE INVALID\n" + "".join(f"  - {r}\n" for r in rep.reasons)
    m = rep.statement
    v = {0: "not sealed", 1: "sealed, not armed yet", 2: "PASS so far", 3: "FAIL"}[m.verdict]
    known = {None: "", True: " (known key)", False: " (key NOT known to this reader)"}[rep.key_known]
    return (
        f"Signature valid{known}. Key ID {rep.key_id.hex()}\n"
        f"Device says: {v}\n"
        f"  Shipment {m.shipment_id!r}, {m.n} records, {m.readings} readings, "
        f"{m.elapsed_s / 3600:.1f} h since sealing\n"
        f"  Out of band {m.out_s} s, longest {m.longest_s} s, "
        f"min {c(m.t_min if m.t_min != 0x7FFF else None)}, "
        f"max {c(m.t_max if m.t_max != fmt.NO_TEMP else None)}\n"
        f"  Drops {m.drops}, boots {m.boots}, taps {m.taps}\n"
        "This is the device's own count. Read the full log for the verdict.\n"
    )
