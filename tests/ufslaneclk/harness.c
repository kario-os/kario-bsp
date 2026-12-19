// SPDX-License-Identifier: GPL-2.0
/*
 * Runs ufs-qcom's lane clocks, suspend, resume and setup_clocks with the
 * core's ufshcd_setup_clocks() (ufs-lane-clk-test.py) on the UFS host's
 * clocks, each counting its enables as the clock framework does. Each
 * step makes the calls the UFS core makes at the recipe's tag and prints
 * every clock's enable count after it, by its clock-names name (ref_clk is
 * RPMh's crystal, bi_tcxo in clk_summary), then what was logged.
 *     harness [--lanes N] [--clocks NAME,...] step...
 * probe      ufshcd_init(): ufshcd_hba_init() turns the core's clocks on,
 *            ufs_qcom_init() takes its lane clocks and ends in
 *            setup_clocks(on, POST_CHANGE), ufshcd_hba_enable()'s
 *            hce_enable_notify(PRE_CHANGE) enables the lane clocks, and
 *            the link starts up
 * gate       ufshcd_gate_work(): the link into hibern8, the clocks off
 * ungate     ufshcd_ungate_work(): the clocks on, the link out of hibern8
 * suspend    runtime or system suspend at the default level, 3 (the device
 *            asleep, the link in hibern8): ufshcd_hold() ungates, then
 *            __ufshcd_wl_suspend() puts the link into hibern8 between
 *            ufs_qcom_suspend()'s PRE_CHANGE and POST_CHANGE, and
 *            ufshcd_suspend() turns the clocks off
 * resume     ufshcd_resume() turns the clocks on, then __ufshcd_wl_resume()
 *            calls ufs_qcom_resume() and takes the link out of hibern8
 * reset      ufshcd_host_reset_and_restore(): the host enabled again
 * lane-fail  ufs_qcom_enable_lane_clks() with rx_lane1_sync_clk failing
 * --lanes N: lanes-per-direction (2 on the 6T and SC7280). --clocks: the
 * UFS node's clock-names in their order, sdm845.dtsi's nine by default.
 * ICE's own handle on ice_core_clk (qcom_ice, enabled at probe, off and on
 * again around each suspend) is not here.
 */
#include <stdarg.h>

#include "fake-kernel.h"

#include UFS_QCOM_H

/* ufs-qcom.c's own, outside the excerpt: registers and bandwidth votes,
 * no clock. */
#define UFS_ICE_SYNC_RST_SEL BIT(3)
#define UFS_ICE_SYNC_RST_SW BIT(4)
#define UFS_MEM_ICE_CFG 0x2600
enum { MODE_MIN };

static const struct {
	u32 mem_bw;
	u32 cfg_bw;
} ufs_qcom_bw_table[1][1][1];

static int ufs_qcom_icc_update_bw(struct ufs_qcom_host *host)
{
	return 0;
}

static int ufs_qcom_icc_set_bw(struct ufs_qcom_host *host, u32 mem_bw, u32 cfg_bw)
{
	return 0;
}

static void ufs_qcom_dev_ref_clk_ctrl(struct ufs_qcom_host *host, bool enable)
{
}

static int ufs_qcom_ice_suspend(struct ufs_qcom_host *host)
{
	return 0;
}

static int ufs_qcom_ice_resume(struct ufs_qcom_host *host)
{
	return 0;
}

#include UFS_QCOM_C

/* drivers/ufs/core/ufshcd-priv.h's, the host's vops being ufs-qcom's */
static inline int ufshcd_vops_setup_clocks(struct ufs_hba *hba, bool on,
					   enum ufs_notify_change_status status)
{
	return ufs_qcom_setup_clocks(hba, on, status);
}

#include UFSHCD_C

enum { MAXCLK = 16 };

struct clk {
	const char *name;
	int enable_count;
	bool fail;
};

/* sdm845.dtsi's ufs_mem_hc: clock-names, in its order */
static struct clk clocks[MAXCLK] = {
	{ .name = "core_clk" }, { .name = "bus_aggr_clk" }, { .name = "iface_clk" },
	{ .name = "core_clk_unipro" }, { .name = "ref_clk" }, { .name = "tx_lane0_sync_clk" },
	{ .name = "rx_lane0_sync_clk" }, { .name = "rx_lane1_sync_clk" }, { .name = "ice_core_clk" },
};
static int nclk = 9;

static struct device ufs_dev = { .name = "1d84000.ufshc" };
static struct ufs_hba hba = { .dev = &ufs_dev, .lanes_per_direction = 2 };
static struct ufs_clk_info clk_info[MAXCLK];
static char line[1024];

void harness_log(const char *fmt, ...)
{
	size_t n = strlen(line);
	va_list ap;

	n += snprintf(line + n, sizeof(line) - n, "; ");
	va_start(ap, fmt);
	vsnprintf(line + n, sizeof(line) - n, fmt, ap);
	va_end(ap);
	n = strlen(line);
	while (n && line[n - 1] == '\n')
		line[--n] = '\0';
}

int clk_prepare_enable(struct clk *clk)
{
	if (!clk)
		return 0;
	if (clk->fail)
		return -EIO;
	clk->enable_count++;
	return 0;
}

/* clk_core_disable()'s WARN, and no change. */
void clk_disable_unprepare(struct clk *clk)
{
	if (!clk)
		return;
	if (clk->enable_count == 0) {
		harness_log("WARN %s already disabled", clk->name);
		return;
	}
	clk->enable_count--;
}

int clk_bulk_prepare_enable(int num_clks, const struct clk_bulk_data *clks)
{
	int i, ret;

	for (i = 0; i < num_clks; i++) {
		ret = clk_prepare_enable(clks[i].clk);
		if (ret) {
			while (i--)
				clk_disable_unprepare(clks[i].clk);
			return ret;
		}
	}
	return 0;
}

void clk_bulk_disable_unprepare(int num_clks, const struct clk_bulk_data *clks)
{
	while (--num_clks >= 0)
		clk_disable_unprepare(clks[num_clks].clk);
}

int devm_clk_bulk_get_all(struct device *dev, struct clk_bulk_data **clks)
{
	struct clk_bulk_data *all = calloc(nclk, sizeof(*all));
	int i;

	for (i = 0; i < nclk; i++) {
		all[i].id = clocks[i].name;
		all[i].clk = &clocks[i];
	}
	*clks = all;
	return nclk;
}

struct clk *devm_clk_get(struct device *dev, const char *id)
{
	int i;

	for (i = 0; i < nclk; i++)
		if (!strcmp(id, clocks[i].name))
			return &clocks[i];
	return ERR_PTR(-ENOENT);
}

static bool gated, suspended, probed;

static void check(int ret, const char *what)
{
	if (ret)
		harness_log("%s returned %d", what, ret);
}

static void probe(void)
{
	struct ufs_qcom_host *host;
	struct ufs_clk_info *clki;
	int i;

	INIT_LIST_HEAD(&hba.clk_list_head);
	for (i = 0; i < nclk; i++) {
		clk_info[i].clk = &clocks[i];
		clk_info[i].name = clocks[i].name;
		list_add_tail(&clk_info[i].list, &hba.clk_list_head);
	}
	ufshcd_set_link_off(&hba);
	check(ufshcd_setup_clocks(&hba, true), "ufshcd_setup_clocks");

	host = calloc(1, sizeof(*host));
	host->hba = &hba;
	hba.priv = host;
	list_for_each_entry(clki, &hba.clk_list_head, list) {
		if (!strcmp(clki->name, "core_clk_unipro"))
			clki->keep_link_active = true;
	}
	check(ufs_qcom_init_lane_clks(host), "ufs_qcom_init_lane_clks");
	check(ufs_qcom_setup_clocks(&hba, true, POST_CHANGE), "ufs_qcom_setup_clocks");
	hba.clk_gating.is_initialized = true;

	check(ufs_qcom_enable_lane_clks(host), "ufs_qcom_enable_lane_clks");
	ufshcd_set_link_active(&hba);
}

static void gate(void)
{
	ufshcd_set_link_hibern8(&hba);
	check(ufshcd_setup_clocks(&hba, false), "ufshcd_setup_clocks");
	hba.clk_gating.state = CLKS_OFF;
	gated = true;
}

static void ungate(void)
{
	check(ufshcd_setup_clocks(&hba, true), "ufshcd_setup_clocks");
	if (ufshcd_is_link_hibern8(&hba))
		ufshcd_set_link_active(&hba);
	gated = false;
}

static void suspend(void)
{
	if (gated)
		ungate();
	check(ufs_qcom_suspend(&hba, UFS_RUNTIME_PM, PRE_CHANGE), "ufs_qcom_suspend");
	ufshcd_set_link_hibern8(&hba);
	check(ufs_qcom_suspend(&hba, UFS_RUNTIME_PM, POST_CHANGE), "ufs_qcom_suspend");
	check(ufshcd_setup_clocks(&hba, false), "ufshcd_setup_clocks");
	hba.clk_gating.state = CLKS_OFF;
	suspended = true;
}

static void resume(void)
{
	check(ufshcd_setup_clocks(&hba, true), "ufshcd_setup_clocks");
	check(ufs_qcom_resume(&hba, UFS_RUNTIME_PM), "ufs_qcom_resume");
	if (ufshcd_is_link_hibern8(&hba))
		ufshcd_set_link_active(&hba);
	suspended = false;
}

static void reset(void)
{
	if (gated)
		ungate();
	check(ufs_qcom_enable_lane_clks(ufshcd_get_variant(&hba)), "ufs_qcom_enable_lane_clks");
	ufshcd_set_link_active(&hba);
}

static void lane_fail(void)
{
	struct clk *rx_lane1 = devm_clk_get(&ufs_dev, "rx_lane1_sync_clk");

	rx_lane1->fail = true;
	harness_log("ufs_qcom_enable_lane_clks returned %d", ufs_qcom_enable_lane_clks(ufshcd_get_variant(&hba)));
	rx_lane1->fail = false;
}

static int set_clocks(char *names)
{
	char *name;

	for (nclk = 0; (name = strsep(&names, ",")); nclk++) {
		if (nclk == MAXCLK || !*name)
			return -1;
		clocks[nclk] = (struct clk){ .name = name };
	}
	return devm_clk_get(&ufs_dev, "rx_lane1_sync_clk") == ERR_PTR(-ENOENT) ? -1 : 0;
}

static int usage(const char *why, const char *arg)
{
	fprintf(stderr, "harness: %s %s\n", why, arg);
	return 2;
}

int main(int argc, char **argv)
{
	char counts[512];
	int i, c;

	for (i = 1; i < argc && !strncmp(argv[i], "--", 2); i++) {
		if (!strcmp(argv[i], "--lanes") && i + 1 < argc)
			hba.lanes_per_direction = atoi(argv[++i]);
		else if (!strcmp(argv[i], "--clocks") && i + 1 < argc) {
			if (set_clocks(argv[++i]))
				return usage("no rx_lane1_sync_clk or a bad list:", argv[i]);
		} else
			return usage("unknown option", argv[i]);
	}
	for (; i < argc; i++) {
		const char *s = argv[i];

		line[0] = '\0';
		if (!strcmp(s, "probe") && !probed) {
			probe();
			probed = true;
		} else if (!probed || (suspended && strcmp(s, "resume") && strcmp(s, "lane-fail")))
			return usage("a step out of order:", s);
		else if (!strcmp(s, "gate") && !gated)
			gate();
		else if (!strcmp(s, "ungate") && gated)
			ungate();
		else if (!strcmp(s, "suspend"))
			suspend();
		else if (!strcmp(s, "resume") && suspended)
			resume();
		else if (!strcmp(s, "reset"))
			reset();
		else if (!strcmp(s, "lane-fail") && (suspended || gated))
			lane_fail();
		else
			return usage("an unknown step or one out of order:", s);
		counts[0] = '\0';
		for (c = 0; c < nclk; c++)
			snprintf(counts + strlen(counts), sizeof(counts) - strlen(counts), "%s%s %d",
				 c ? ", " : "", clocks[c].name, clocks[c].enable_count);
		printf("%s: %s%s\n", s, counts, line);
	}
	return 0;
}
