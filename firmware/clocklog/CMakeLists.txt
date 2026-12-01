# Copyright (c) 2026 Cold-witness contributors
# SPDX-License-Identifier: MIT
#
# Clock-log build: wakes on a fixed GRTC grid and prints the GRTC count and
# the die temperature over the console UART, for the PC logger in clock/.
# boards/ here includes the logger's board overlay, so both apps see the
# same pins, partitions and LFXO load.

cmake_minimum_required(VERSION 3.20.0)
find_package(Zephyr REQUIRED HINTS $ENV{ZEPHYR_BASE})
project(cold_witness_clocklog)

target_sources(app PRIVATE src/main.c)
