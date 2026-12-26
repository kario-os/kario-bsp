// SPDX-License-Identifier: GPL-2.0
/*
 * Runs the UFS core's ufshcd_suspend() and ufshcd_resume() (ufs-opp-test.py:
 * linux-yocto 6.18.54's, with the QCM6490 machine's patch 0018 or without)
 * on sc7280.dtsi's UFS OPP table, over the OPP core and genpd as 6.18 has
 * them. Each step prints the level the controller asks of CX (its
 * performance state on its power domain, the UFS GDSC, which passes it on
 * to CX), the OPP set ("off" once the table is disabled) and whether the
 * clocks are on, then what was logged.
 *     harness [--no-devfreq] step...
 * probe            ufshcd_init(): the clocks on, then ufshcd_init_clocks()'s
 *                  highest OPP (ufshcd_opp_set_rate(hba, ULONG_MAX))
 * scale-75, scale-150, scale-300
 *                  devfreq's target: ufshcd_scale_clks() sets the OPP of
 *                  75, 150 or 300 MHz, which devfreq keeps as previous_freq
 * runtime-suspend  genpd_runtime_suspend(): ufshcd_runtime_suspend(), then
 *                  genpd drops the device's level and keeps it
 * runtime-resume   genpd_runtime_resume(): genpd sets the kept level, then
 *                  ufshcd_runtime_resume(); a failure drops it again
 * system-suspend   ufshcd_system_suspend(): ufshcd_suspend() unless runtime
 *                  suspended; genpd's noirq suspend leaves the level
 * system-resume    ufshcd_system_resume(): ufshcd_resume() unless runtime
 *                  suspended
 * drop-fail        the next dev_pm_opp_set_rate(dev, 0) fails
 * set-fail         the next OPP set fails
 * --no-devfreq: no clock scaling (hba->devfreq NULL). devfreq's
 * previous_freq is 0 until its first target (UFS gives it no initial_freq).
 */
#include <errno.h>
#include <limits.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef unsigned int u32;

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define MAX_ERRNO 4095

static inline void *ERR_PTR(long error)
{
	return (void *)error;
}

static inline long PTR_ERR(const void *ptr)
{
	return (long)ptr;
}

static inline bool IS_ERR(const void *ptr)
{
	return (unsigned long)ptr >= (unsigned long)-MAX_ERRNO;
}

struct device {
	const char *name;
};

struct devfreq {
	unsigned long previous_freq;
};

enum clk_gating_state { CLKS_OFF, CLKS_ON };
enum ufs_event_type { UFS_EVT_SUSPEND_ERR, UFS_EVT_RESUME_ERR };

/* include/ufs/ufshcd.h's members the excerpt uses; opp_suspend_freq is
 * patch 0018's, which the pristine excerpt never reads. */
struct ufs_hba {
	struct device *dev;
	bool is_powered;
	bool use_pm_opp;
	struct devfreq *devfreq;
	struct {
		enum clk_gating_state state;
	} clk_gating;
	unsigned long opp_suspend_freq;
};

struct dev_pm_opp {
	unsigned long rate;
	unsigned int level;
};

/* sc7280.dtsi's ufs_opp_table: core_clk's rate and the CX level each OPP
 * requires (rpmhpd_opp_low_svs, _svs and _nom). */
static struct dev_pm_opp opps[] = {
	{ 75000000, 64 }, { 150000000, 128 }, { 300000000, 256 },
};

static char line[1024];
static bool clocks_on, irq_on, vreg_lpm;
/* the OPP table's current_opp and enabled */
static struct dev_pm_opp *current_opp;
static bool opp_enabled;
/* genpd's performance state of the device and the one it keeps across a
 * runtime suspend (gpd_data->performance_state and ->rpm_pstate) */
static unsigned int pstate, rpm_pstate;
static bool fail_drop, fail_set;

static void harness_log(const char *fmt, ...)
{
	size_t n = strlen(line);
	va_list ap;

	n += snprintf(line + n, sizeof(line) - n, "; ");
	va_start(ap, fmt);
	vsnprintf(line + n, sizeof(line) - n, fmt, ap);
	va_end(ap);
}

static struct dev_pm_opp *dev_pm_opp_find_freq_floor_indexed(struct device *dev, unsigned long *freq,
							     u32 index)
{
	int i;

	for (i = ARRAY_SIZE(opps) - 1; i >= 0; i--) {
		if (opps[i].rate <= *freq) {
			*freq = opps[i].rate;
			return &opps[i];
		}
	}
	return ERR_PTR(-ERANGE);
}

/* _set_opp(): nothing to do for the OPP already set on an enabled table;
 * otherwise the required OPPs' level becomes the device's. */
static int dev_pm_opp_set_opp(struct device *dev, struct dev_pm_opp *opp)
{
	if (fail_set) {
		fail_set = false;
		return -EIO;
	}
	if (opp == current_opp && opp_enabled)
		return 0;
	current_opp = opp;
	opp_enabled = true;
	pstate = opp->level;
	return 0;
}

static void dev_pm_opp_put(struct dev_pm_opp *opp)
{
}

/* dev_pm_opp_set_rate(dev, 0): _disable_opp_table() drops the required
 * OPPs' level and disables the table, keeping current_opp. Only the
 * patched excerpt calls it. */
int dev_pm_opp_set_rate(struct device *dev, unsigned long target_freq)
{
	if (target_freq) {
		harness_log("dev_pm_opp_set_rate(%lu)", target_freq);
		return -EINVAL;
	}
	if (fail_drop) {
		fail_drop = false;
		return -EIO;
	}
	if (!opp_enabled)
		return 0;
	pstate = 0;
	opp_enabled = false;
	return 0;
}

static void ufshcd_disable_irq(struct ufs_hba *hba)
{
	irq_on = false;
}

static void ufshcd_enable_irq(struct ufs_hba *hba)
{
	irq_on = true;
}

static int ufshcd_setup_clocks(struct ufs_hba *hba, bool on)
{
	clocks_on = on;
	return 0;
}

static bool ufshcd_is_clkgating_allowed(struct ufs_hba *hba)
{
	return true;
}

#define trace_ufshcd_clk_gating(hba, state) do { } while (0)

static void ufshcd_vreg_set_lpm(struct ufs_hba *hba)
{
	vreg_lpm = true;
}

static void ufshcd_hba_vreg_set_lpm(struct ufs_hba *hba)
{
}

static void ufshcd_pm_qos_update(struct ufs_hba *hba, bool on)
{
}

static void ufshcd_hba_vreg_set_hpm(struct ufs_hba *hba)
{
}

static int ufshcd_vreg_set_hpm(struct ufs_hba *hba)
{
	vreg_lpm = false;
	return 0;
}

static void ufshcd_update_evt_hist(struct ufs_hba *hba, u32 id, u32 val)
{
	harness_log("%s %d", id == UFS_EVT_SUSPEND_ERR ? "UFS_EVT_SUSPEND_ERR" : "UFS_EVT_RESUME_ERR",
		    (int)val);
}

#include UFSHCD_C

static struct device ufs_dev = { .name = "1d84000.ufshc" };
static struct devfreq devfreq;
static struct ufs_hba hba = { .dev = &ufs_dev, .devfreq = &devfreq };
static bool probed, runtime_suspended, system_suspended;

static void check(int ret, const char *what)
{
	if (ret)
		harness_log("%s returned %d", what, ret);
}

static void probe(void)
{
	hba.is_powered = true;
	hba.use_pm_opp = true;
	clocks_on = true;
	irq_on = true;
	check(ufshcd_opp_set_rate(&hba, ULONG_MAX), "ufshcd_opp_set_rate");
	hba.clk_gating.state = CLKS_ON;
}

static void scale(unsigned long freq)
{
	int ret = ufshcd_opp_set_rate(&hba, freq);

	check(ret, "ufshcd_opp_set_rate");
	if (!ret)
		devfreq.previous_freq = freq;
}

static void runtime_suspend(void)
{
	int ret = ufshcd_suspend(&hba);

	check(ret, "ufshcd_suspend");
	if (ret)
		return;
	rpm_pstate = pstate;
	pstate = 0;
	runtime_suspended = true;
}

static void runtime_resume(void)
{
	int ret;

	if (rpm_pstate)
		pstate = rpm_pstate;
	ret = ufshcd_resume(&hba);
	check(ret, "ufshcd_resume");
	if (ret) {
		rpm_pstate = pstate;
		pstate = 0;
		return;
	}
	runtime_suspended = false;
}

static void system_suspend(void)
{
	if (!runtime_suspended)
		check(ufshcd_suspend(&hba), "ufshcd_suspend");
	system_suspended = true;
}

static void system_resume(void)
{
	if (!runtime_suspended)
		check(ufshcd_resume(&hba), "ufshcd_resume");
	system_suspended = false;
}

static int usage(const char *why, const char *arg)
{
	fprintf(stderr, "harness: %s %s\n", why, arg);
	return 2;
}

int main(int argc, char **argv)
{
	char opp[32];
	int i;

	for (i = 1; i < argc && !strncmp(argv[i], "--", 2); i++) {
		if (!strcmp(argv[i], "--no-devfreq"))
			hba.devfreq = NULL;
		else
			return usage("unknown option", argv[i]);
	}
	for (; i < argc; i++) {
		const char *s = argv[i];
		bool awake = probed && !runtime_suspended && !system_suspended;

		line[0] = '\0';
		if (!strcmp(s, "probe") && !probed) {
			probe();
			probed = true;
		} else if (!strncmp(s, "scale-", 6) && awake && hba.devfreq) {
			scale(strtoul(s + 6, NULL, 10) * 1000000);
		} else if (!strcmp(s, "runtime-suspend") && awake) {
			runtime_suspend();
		} else if (!strcmp(s, "runtime-resume") && runtime_suspended && !system_suspended) {
			runtime_resume();
		} else if (!strcmp(s, "system-suspend") && probed && !system_suspended) {
			system_suspend();
		} else if (!strcmp(s, "system-resume") && system_suspended) {
			system_resume();
		} else if (!strcmp(s, "drop-fail") && probed) {
			fail_drop = true;
		} else if (!strcmp(s, "set-fail") && probed) {
			fail_set = true;
		} else {
			return usage("an unknown step or one out of order:", s);
		}
		if (opp_enabled)
			snprintf(opp, sizeof(opp), "%lu", current_opp->rate);
		else
			snprintf(opp, sizeof(opp), "off");
		printf("%s: cx %u, opp %s, clocks %s%s\n", s, pstate, opp, clocks_on ? "on" : "off", line);
	}
	return 0;
}
