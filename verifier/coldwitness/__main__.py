"""Command line.

    python -m coldwitness verify LOG.cwlog [--nonce HEX] [--known-key HEX ...]
                                           [--chart OUT.png] [--json]
    python -m coldwitness link URL [--known-key HEX ...]

Exit code 0 for PASS (or a valid link), 1 for FAIL, 2 for INCOMPLETE,
3 for INVALID.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import report
from .verify import FAIL, INCOMPLETE, INVALID, PASS, verify_link, verify_log

EXIT = {PASS: 0, FAIL: 1, INCOMPLETE: 2, INVALID: 3}


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    p = argparse.ArgumentParser(prog="coldwitness")
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify", help="check a log file and judge the trip")
    v.add_argument("log")
    v.add_argument("--nonce", help="the 16-byte nonce this reader sent, hex")
    v.add_argument("--known-key", action="append", default=None, help="trusted key ID, hex")
    v.add_argument("--chart", help="write a PNG chart here")
    v.add_argument("--json", action="store_true", help="print the summary as JSON")
    k = sub.add_parser("link", help="check an NFC link")
    k.add_argument("url")
    k.add_argument("--known-key", action="append", default=None)
    a = p.parse_args(argv)

    keys = [bytes.fromhex(x) for x in a.known_key] if a.known_key else None
    if a.cmd == "link":
        rep = verify_link(a.url, keys)
        print(report.link_text(rep), end="")
        return 0 if rep.valid else EXIT[INVALID]

    with open(a.log, "rb") as f:
        data = f.read()
    rep = verify_log(data, bytes.fromhex(a.nonce) if a.nonce else None, keys)
    if a.json:
        print(json.dumps(report.summary(rep), indent=2))
    else:
        print(report.text(rep), end="")
    if a.chart and rep.verdict != INVALID:
        from . import chart

        chart.draw(rep, a.chart)
    return EXIT[rep.verdict]


if __name__ == "__main__":
    sys.exit(main())
