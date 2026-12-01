# Phone receiver

The receiver is a fork of Würth Elektronik's Bluetooth LE Terminal app,
whose source Würth publishes on GitHub. It lives in its own repository,
github.com/rahuljeyaraj/cold-witness-app, forked with GitHub's Fork
button so the link to the original stays visible. That app is under
Würth's own licence, not an open-source licence, and the fork stays under
it.

Its web build is served at https://rahuljeyaraj.github.io/cold-witness-app/.
That is the address in the NFC link (`docs/FORMAT.md` section 7): the tap
opens it with the signed statement after `#`, and the page checks the
signature on the phone and shows the verdict.

The checking code is the MIT verifier in `../verifier/ts`, which the fork
takes in as a git submodule. Nothing from the fork is copied into this
repository.
