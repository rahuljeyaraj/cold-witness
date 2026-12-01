/*
 * Copyright (c) 2026 Cold-witness contributors
 * SPDX-License-Identifier: MIT
 *
 * Clock-log build. Wakes on a fixed grid in the GRTC count and prints one
 * line per wake over the console UART. The PC logger (clock/clocklog.py)
 * stamps each line with the PC's time; clock/clockfit.py fits the rate.
 *
 * Lines (clock/README.md):
 *   #CWCLK v=1 hz=<GRTC Hz> src=<lfxo|lflprc|lfclk> sleep=<off|idle>
 *          period=<s> board=<target>        after any boot that is not
 *                                           a GRTC wake
 *   CWCLK,<GRTC count>,<die temp in mC>,<reset cause>
 *
 * The reset cause is Zephyr's hwinfo bit set, in hex, for the boot just
 * before the line, and 0 on later lines of the same boot. In System OFF
 * every wake is a boot, so 800 (RESET_CLOCK) is the normal value there.
 *
 * Crystal build: sleeps in System OFF and wakes from the GRTC, as the
 * logger will. RC build: the GRTC runs from LFLPRC, which stops in
 * System OFF, so it idles in System ON instead.
 */

#include <inttypes.h>
#include <zephyr/kernel.h>
#include <zephyr/device.h>
#include <zephyr/drivers/hwinfo.h>
#include <zephyr/drivers/sensor.h>
#include <zephyr/drivers/timer/nrf_grtc_timer.h>
#include <zephyr/sys/printk.h>
#if defined(CONFIG_CW_CLOCKLOG_SYSTEM_OFF)
#include <zephyr/pm/device.h>
#include <zephyr/sys/poweroff.h>
#endif

#if defined(CONFIG_NRF_GRTC_TIMER_SOURCE_LFXO)
#define GRTC_SRC "lfxo"
#elif defined(CONFIG_NRF_GRTC_TIMER_SOURCE_LFLPRC)
#define GRTC_SRC "lflprc"
#else
#define GRTC_SRC "lfclk"
#endif

#define SLEEP_MODE (IS_ENABLED(CONFIG_CW_CLOCKLOG_SYSTEM_OFF) ? "off" : "idle")

#define TEMP_NODE DT_NODELABEL(temp)

static int read_temp_mc(int32_t *mc)
{
#if DT_NODE_HAS_STATUS_OKAY(TEMP_NODE)
	const struct device *dev = DEVICE_DT_GET(TEMP_NODE);
	struct sensor_value v;
	int err;

	if (!device_is_ready(dev)) {
		return -ENODEV;
	}
	err = sensor_sample_fetch(dev);
	if (err == 0) {
		err = sensor_channel_get(dev, SENSOR_CHAN_DIE_TEMP, &v);
	}
	if (err == 0) {
		*mc = (int32_t)sensor_value_to_milli(&v);
	}
	return err;
#else
	return -ENOTSUP;
#endif
}

/*
 * Temperature first, then the GRTC read and the print back to back, so
 * each line leaves the UART a fixed time after its count was taken.
 */
static void log_wake(uint32_t reset)
{
	char temp[12] = "";
	int32_t mc;

	if (read_temp_mc(&mc) == 0) {
		snprintk(temp, sizeof(temp), "%d", mc);
	}
	printk("CWCLK,%" PRIu64 ",%s,%x\n", z_nrf_grtc_timer_read(), temp, reset);
}

/* GRTC counts until the next grid point, at least 10 ms away. */
static uint64_t cycles_to_next(uint32_t hz)
{
	const uint64_t period = (uint64_t)CONFIG_CW_CLOCKLOG_PERIOD_S * hz;
	uint64_t now = z_nrf_grtc_timer_read();
	uint64_t next = (now / period + 1) * period;

	if (next - now < hz / 100) {
		next += period;
	}
	return next - now;
}

int main(void)
{
	const uint32_t hz = sys_clock_hw_cycles_per_sec();
	uint32_t reset = 0;

	(void)hwinfo_get_reset_cause(&reset);
	(void)hwinfo_clear_reset_cause();

	if (!(reset & RESET_CLOCK)) {
		printk("#CWCLK v=1 hz=%u src=%s sleep=%s period=%d board=%s\n", hz,
		       GRTC_SRC, SLEEP_MODE, CONFIG_CW_CLOCKLOG_PERIOD_S,
		       CONFIG_BOARD_TARGET);
	}
	log_wake(reset);

#if defined(CONFIG_CW_CLOCKLOG_SYSTEM_OFF)
	const struct device *const cons = DEVICE_DT_GET(DT_CHOSEN(zephyr_console));
	uint64_t us = cycles_to_next(hz) * USEC_PER_SEC / hz;
	int err = z_nrf_grtc_wakeup_prepare(us);

	if (err < 0) {
		printk("#CWCLK error=wakeup_prepare %d\n", err);
		return 0;
	}
	/* Suspending the UARTE lets the last byte out before power-off. */
	(void)pm_device_action_run(cons, PM_DEVICE_ACTION_SUSPEND);
	sys_poweroff();
#else
	for (;;) {
		k_sleep(K_USEC(cycles_to_next(hz) * USEC_PER_SEC / hz));
		log_wake(0);
	}
#endif
	return 0;
}
