# Verifier, TypeScript

The same checks as the Python verifier one folder up, for the phone page
and any browser or Node program. It is a line-by-line port of
`coldwitness/fmt.py` and `coldwitness/verify.py`, and its tests run it on
every file in `../../vectors/`: it must give the same verdict and the same
numbers as the JSON beside each log.

No runtime dependencies. SHA-256 for the hash chain is done here
(synchronous, so a 70,000-record log hashes in one pass); the ECDSA P-256
signature is checked with WebCrypto, which needs a secure origin (HTTPS or
localhost) in a browser and Node 20 or newer outside one.

## Use

```ts
import { verifyLink, verifyLog, summary } from './src';

const link = await verifyLink(location.hash);   // the NFC tap
link.valid;              // signature checks and key ID matches the key
link.statement.verdict;  // the device's running view: 0 to 3

const rep = await verifyLog(bytes, nonce, knownKeyIds);  // a .cwlog file
rep.verdict;             // PASS, FAIL, INCOMPLETE or INVALID
rep.judgement;           // excursions, no-data spans, rows for a chart
summary(rep);            // the numbers in vectors/*.json
```

## Test

```
npm ci
npm test
```

`npm test` type-checks against the same `lib` the phone app compiles with
(ES2018 and DOM), bundles the test with esbuild and runs it with Node's
test runner. Besides the vectors it checks that every one-byte edit of
the hand trip and every one-character edit of a link is refused.

## How the phone app uses it

The receiver, a fork of Würth Elektronik's Bluetooth LE Terminal app
(github.com/rahuljeyaraj/cold-witness-app), takes this repository as a git
submodule and imports `verifier/ts/src`. This folder stays MIT and has no
code from that app.
