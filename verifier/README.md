# Verifier

Checks a Cold-witness log: parses the records, rebuilds the hash chain,
checks the device signature, applies the clock correction and the seal
record's rules, and gives the verdict.

Coming next: a Python verifier with generated test trips, then a TypeScript
module for the phone that must agree with it on every test vector.
