"""Temperature chart of a judged trip. Needs matplotlib."""

from __future__ import annotations

from .verify import INVALID, Report


def draw(rep: Report, path: str) -> None:
    if rep.verdict == INVALID:
        raise ValueError("an invalid log has nothing to chart")
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    s, j = rep.seal, rep.judgement
    t0 = s.seal_phone_ms

    def h(ms: float) -> float:
        return (ms - t0) / 3_600_000

    placed = [r for r in j.rows if r.real_ms is not None and r.temp is not None]
    fig, ax = plt.subplots(figsize=(11, 4.2), dpi=110)
    ax.axhspan(s.band_low / 100, s.band_high / 100, color="#2a9d8f", alpha=0.12, lw=0)
    for y in (s.band_low, s.band_high):
        ax.axhline(y / 100, color="#2a9d8f", lw=0.8)

    for e in j.excursions:
        if e.start_ms is not None and e.end_ms is not None:
            ax.axvspan(h(e.start_ms), h(e.end_ms), color="#e63946",
                       alpha=0.18 if e.counted else 0.07, lw=0)
    for x in j.nodata:
        if x.start_ms is not None and x.end_ms is not None:
            ax.axvspan(h(x.start_ms), h(x.end_ms), color="#888888", alpha=0.25, lw=0,
                       hatch="//")

    # The line breaks at each time break so it never joins across a gap.
    for seg in sorted({r.seg for r in placed}):
        pts = [r for r in placed if r.seg == seg]
        ax.plot([h(r.real_ms) for r in pts], [r.temp / 100 for r in pts],
                color="#1d3557", lw=1.1)
    un = [r for r in placed if not r.armed]
    if un:
        ax.plot([h(r.real_ms) for r in un], [r.temp / 100 for r in un], ".",
                color="#999999", ms=2, label="before arming")
    out = [r for r in placed if r.armed and r.out]
    if out:
        ax.plot([h(r.real_ms) for r in out], [r.temp / 100 for r in out], ".",
                color="#e63946", ms=3, label="out of band")

    marks = {"DROP": ("#f4a261", "drop"), "BOOT": ("#6a4c93", "reset"),
             "TAP": ("#457b9d", "tap"), "BUTTON": ("#e9c46a", "button (box open)"),
             "ARRIVE": ("#2a9d8f", "arrival")}
    seen = set()
    for e in j.events:
        if e.type in marks and e.real_ms is not None:
            col, lab = marks[e.type]
            ax.axvline(h(e.real_ms), color=col, lw=1, ls="--",
                       label=None if lab in seen else lab)
            seen.add(lab)

    ax.set_xlabel("hours since sealing (corrected)" if j.anchored else "hours since sealing (device time)")
    ax.set_ylabel("°C")
    ax.set_title(f"{s.shipment_id}  {rep.verdict}  out of band {j.out_s / 60:.1f} min")
    ax.grid(alpha=0.25)
    ax.legend(loc="upper right", fontsize=8)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
