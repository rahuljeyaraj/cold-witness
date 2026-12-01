# Firmware

nRF Connect SDK v3.4.2 application for the Proteus-IV board, built for
`ophelia4ev/nrf54l15/cpuapp`.

Right now this is a copy of Zephyr's `samples/bluetooth/peripheral` from
`nrfconnect/sdk-zephyr` at tag `ncs-v3.4.2`, with the project and device
names changed. Those files keep their Apache-2.0 headers. It exists to prove
the toolchain, the local build and CI. The logger replaces it.

Next: the Proteus-IV overlay on top of the Ophelia-IV board files, with RC
and crystal config fragments.

Build with `..\scripts\build.ps1`, flash with `..\scripts\flash.ps1`.
