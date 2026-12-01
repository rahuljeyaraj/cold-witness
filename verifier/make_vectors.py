"""Write the shared test vectors to ../vectors/.

    python make_vectors.py

For each trip in coldwitness/trips.py: NAME.cwlog (FORMAT.md section 12)
and NAME.json with what any verifier must find in it. Plus tampered copies.
The bytes are deterministic: the test key is fixed and signing is RFC 6979.
"""

from __future__ import annotations

import json
import pathlib

from coldwitness import fmt, report
from coldwitness.sim import simulate
from coldwitness.trips import TRIPS
from coldwitness.verify import verify_link, verify_log

OUT = pathlib.Path(__file__).resolve().parent.parent / "vectors"


def write(name: str, data: bytes, desc: str, nonce: bytes | None, link: str | None,
          expected_verdict: str, pubkey: bytes) -> None:
    rep = verify_log(data, nonce)
    got = report.summary(rep)
    if got["verdict"] != expected_verdict:
        raise SystemExit(f"{name}: built for {expected_verdict}, verifier says {got['verdict']}")
    doc = {
        "name": name,
        "description": desc,
        "file": f"{name}.cwlog",
        "nonce": nonce.hex() if nonce else None,
        "key_id": fmt.key_id_of(pubkey).hex(),
        "expected": got,
    }
    if link is not None:
        lr = verify_link(link)
        doc["link"] = link
        doc["link_valid"] = lr.valid
    (OUT / f"{name}.cwlog").write_bytes(data)
    (OUT / f"{name}.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8",
                                      newline="\n")
    print(f"{name:<22} {got['verdict']:<10} {len(data):>7} bytes")


def main() -> None:
    OUT.mkdir(exist_ok=True)
    trips = {}
    for name, (spec, verdict, desc) in TRIPS.items():
        t = simulate(spec)
        trips[name] = t
        write(name, t.logfile, desc, t.nonce, t.link, verdict, t.pubkey)

    # Tampered copies of the clean trip.
    t = trips["clean"]
    hdr = fmt.FILE_HEADER_LEN
    data = bytearray(t.logfile)
    # Reading 2000 is warmed by 1.00 °C: a one-step edit of a temperature.
    rec = fmt.Record.parse(bytes(data[hdr + 1999 * 16 : hdr + 2000 * 16]))
    assert rec.type == fmt.READING
    fixed = fmt.Record.reading(rec.seq, rec.t, rec.temp + 100).pack()
    data[hdr + 1999 * 16 : hdr + 2000 * 16] = fixed
    write("tampered_reading", bytes(data),
          "The clean trip with reading 2000 raised by 1.00 °C after signing.",
          t.nonce, None, "INVALID", t.pubkey)

    # The last two records cut off, so the arrival is hidden.
    write("tampered_truncated", t.logfile[:-32],
          "The clean trip with its last two records removed.",
          t.nonce, None, "INVALID", t.pubkey)

    # A link with one character of the statement changed.
    head, frag = t.link.split("#")
    parts = frag.split(".")
    i = 40
    parts[1] = parts[1][:i] + ("B" if parts[1][i] != "B" else "C") + parts[1][i + 1 :]
    bad_link = head + "#" + ".".join(parts)
    assert not verify_link(bad_link).valid
    doc = {
        "name": "tampered_link",
        "description": "The clean trip's arrival link with one character of the statement changed.",
        "link": bad_link,
        "link_valid": False,
    }
    (OUT / "tampered_link.json").write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8",
                                            newline="\n")
    print(f"{'tampered_link':<22} link invalid")


if __name__ == "__main__":
    main()
