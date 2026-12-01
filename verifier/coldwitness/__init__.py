"""Cold-witness verifier: checks and judges logs in docs/FORMAT.md format."""

from .verify import FAIL, INCOMPLETE, INVALID, PASS, judge, verify_link, verify_log

__all__ = ["PASS", "FAIL", "INCOMPLETE", "INVALID", "judge", "verify_log", "verify_link"]
__version__ = "0.1.0"
