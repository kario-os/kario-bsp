// SPDX-License-Identifier: GPL-2.0
/*
 * Runs the kernel's BCM voter and RPMh cache (alc-vote-test.py) on an
 * apps RSC that records what reaches it. Each step prints one line of the
 * commands the RSC took in it; the last line is what each resource holds
 * while the apps subsystem is powered down: its sleep TCS command if it
 * has one, else its last active-only vote, else the boot loader's.
 *     harness [--no-alc] [--no-answer] step...
 * A step is probe (the voter probes, as at boot), cx (rpmhpd's vote on
 * cx.lvl: level 3 active and awake, 0 asleep) or suspend (the last CPU
 * powers down: rpmh_flush()). --no-alc: cmd-db has no ALC; --no-answer:
 * the RSC never completes an active-only request.
 */
#include <stdarg.h>

#include "fake-kernel.h"

#include RPMH_C
#include BCM_VOTER_C

enum { ALC, CX, NRES };

static const struct {
	const char *name;
	u32 addr;
	bool bcm;
} res[NRES] = {
	[ALC] = { "ALC", 0x50050, true },
	[CX] = { "cx.lvl", 0x30010, false },
};

static bool no_alc, no_answer;
static bool touched[NRES], has_amc[NRES], has_sleep[NRES];
static u32 amc[NRES], sleep_tcs[NRES];
static char line[1024];

static struct rsc_drv rsc;
static struct device rsc_dev = { .driver_data = &rsc };
static struct device_node voter_np = { .name = "bcm-voter" };
static struct platform_device voter = { .dev = { .parent = &rsc_dev, .of_node = &voter_np } };
static struct device rpmhpd = { .parent = &rsc_dev };

void harness_log(const char *fmt, ...)
{
	size_t n = strlen(line);
	va_list ap;

	n += snprintf(line + n, sizeof(line) - n, "%s", n ? "; " : " ");
	va_start(ap, fmt);
	vsnprintf(line + n, sizeof(line) - n, fmt, ap);
	va_end(ap);
	n = strlen(line);
	while (n && line[n - 1] == '\n')
		line[--n] = '\0';
}

u32 cmd_db_read_addr(const char *resource_id)
{
	int i;

	for (i = 0; i < NRES; i++)
		if (!strcmp(resource_id, res[i].name))
			return i == ALC && no_alc ? 0 : res[i].addr;
	return 0;
}

static int lookup(u32 addr)
{
	int i;

	for (i = 0; i < NRES; i++)
		if (res[i].addr == addr)
			return i;
	fprintf(stderr, "harness: a command for unknown address %#x\n", addr);
	exit(2);
}

static const char *value(int r, u32 data)
{
	static char buf[64];

	if (!res[r].bcm)
		snprintf(buf, sizeof(buf), "%u", data);
	else if (!(data & BCM_TCS_CMD_VALID_MASK))
		snprintf(buf, sizeof(buf), "off");
	else
		snprintf(buf, sizeof(buf), "(%lu, %lu)", (data & BCM_TCS_CMD_VOTE_X_MASK) >> 14,
			 data & BCM_TCS_CMD_VOTE_Y_MASK);
	return buf;
}

int rpmh_rsc_send_data(struct rsc_drv *drv, const struct tcs_request *msg)
{
	u32 i;

	for (i = 0; i < msg->num_cmds; i++) {
		int r = lookup(msg->cmds[i].addr);

		harness_log("amc %s %s%s", res[r].name, value(r, msg->cmds[i].data), no_answer ? " unanswered" : "");
		touched[r] = true;
		if (!no_answer) {
			has_amc[r] = true;
			amc[r] = msg->cmds[i].data;
		}
	}
	if (!no_answer)
		rpmh_tx_done(msg);
	return 0;
}

int rpmh_rsc_write_ctrl_data(struct rsc_drv *drv, const struct tcs_request *msg)
{
	u32 i;

	for (i = 0; i < msg->num_cmds; i++) {
		int r = lookup(msg->cmds[i].addr);

		harness_log("%s %s %s", msg->state == RPMH_SLEEP_STATE ? "sleep" : "wake", res[r].name,
			    value(r, msg->cmds[i].data));
		touched[r] = true;
		if (msg->state == RPMH_SLEEP_STATE) {
			has_sleep[r] = true;
			sleep_tcs[r] = msg->cmds[i].data;
		}
	}
	return 0;
}

void rpmh_rsc_invalidate(struct rsc_drv *drv)
{
	memset(has_sleep, 0, sizeof(has_sleep));
}

void rpmh_rsc_write_next_wakeup(struct rsc_drv *drv)
{
}

static void cx(void)
{
	static const enum rpmh_state states[] = { RPMH_ACTIVE_ONLY_STATE, RPMH_WAKE_ONLY_STATE, RPMH_SLEEP_STATE };
	static const u32 levels[] = { 3, 3, 0 };
	int i;

	for (i = 0; i < 3; i++) {
		struct tcs_cmd cmd = { .addr = res[CX].addr, .data = levels[i] };

		if (rpmh_write(&rpmhpd, states[i], &cmd, 1))
			harness_log("rpmhpd: rpmh_write failed");
	}
}

int main(int argc, char **argv)
{
	int i, r, ret;

	for (i = 1; i < argc && !strncmp(argv[i], "--", 2); i++) {
		if (!strcmp(argv[i], "--no-alc"))
			no_alc = true;
		else if (!strcmp(argv[i], "--no-answer"))
			no_answer = true;
		else {
			fprintf(stderr, "harness: unknown option %s\n", argv[i]);
			return 2;
		}
	}
	INIT_LIST_HEAD(&rsc.client.cache);
	INIT_LIST_HEAD(&rsc.client.batch_cache);
	for (; i < argc; i++) {
		line[0] = '\0';
		if (!strcmp(argv[i], "probe")) {
			ret = harness_driver->probe(&voter);
			if (ret)
				harness_log("probe returned %d", ret);
		} else if (!strcmp(argv[i], "cx")) {
			cx();
		} else if (!strcmp(argv[i], "suspend")) {
			ret = rpmh_flush(&rsc.client);
			if (ret)
				harness_log("rpmh_flush returned %d", ret);
		} else {
			fprintf(stderr, "harness: unknown step %s\n", argv[i]);
			return 2;
		}
		printf("%s:%s\n", argv[i], line);
	}
	line[0] = '\0';
	for (r = 0; r < NRES; r++) {
		if (r == ALC ? no_alc : !touched[r])
			continue;
		if (has_sleep[r])
			harness_log("%s %s", res[r].name, value(r, sleep_tcs[r]));
		else if (has_amc[r])
			harness_log("%s %s", res[r].name, value(r, amc[r]));
		else
			harness_log("%s boot loader's", res[r].name);
	}
	printf("asleep:%s\n", line);
	return 0;
}
