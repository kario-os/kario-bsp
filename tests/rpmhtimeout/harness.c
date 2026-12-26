// SPDX-License-Identifier: GPL-2.0
/*
 * Runs the kernel's RPMh client (rpmh-timeout-test.py: tests/alcvote/rpmh.c,
 * the tag's, with the recipe's patches of it) on an apps RSC whose TX done
 * comes at once, late (after the 10 s rpmh_write() and rpmh_write_batch()
 * wait with a timeout) or never. Each step prints one line of what
 * happened in it, ending with what the call returned and, if any, how many
 * requests the TCS still held then: memory its caller has given back,
 * which the TX done, when it comes, completes.
 *     harness step...
 * A step is write (rpmh_write(), one active-only command) or batch
 * (rpmh_write_batch(), two active-only batches of one command each),
 * answered at once; write-late or batch-late, answered late; or
 * write-never, never answered.
 */
#include <stdarg.h>

#include "fake-kernel.h"

void wait_for_completion(struct completion *c);

#undef WARN_ON
#define WARN_ON(cond) ({ int __ret = !!(cond); if (__ret) harness_log("WARN_ON"); __ret; })
#define WARN(cond, fmt, ...) ({ int __ret = !!(cond); if (__ret) harness_log("WARN " fmt, ##__VA_ARGS__); __ret; })
#define WARN_ONCE(cond, fmt, ...) ({                                    \
	static bool __warned;                                           \
	int __ret = !!(cond);                                           \
	if (__ret && !__warned) {                                       \
		__warned = true;                                        \
		harness_log("WARN " fmt, ##__VA_ARGS__);               \
	}                                                               \
	__ret;                                                          \
})
#define jiffies_to_msecs(j) ((unsigned int)(j))

#include RPMH_C

enum answer { AT_ONCE, LATE, NEVER };

static enum answer answer;
static const struct tcs_request *held[8];
static int nheld;
static const char *step;
static char line[1024];

static struct rsc_drv rsc;
static struct device rsc_dev = { .driver_data = &rsc };
static struct device client = { .parent = &rsc_dev };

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

int rpmh_rsc_send_data(struct rsc_drv *drv, const struct tcs_request *msg)
{
	harness_log("sent %#x", msg->cmds[0].addr);
	if (answer == AT_ONCE)
		rpmh_tx_done(msg);
	else
		held[nheld++] = msg;
	return 0;
}

int rpmh_rsc_write_ctrl_data(struct rsc_drv *drv, const struct tcs_request *msg)
{
	return 0;
}

void rpmh_rsc_invalidate(struct rsc_drv *drv)
{
}

void rpmh_rsc_write_next_wakeup(struct rsc_drv *drv)
{
}

/* A late TX done comes while its caller waits with no timeout. */
void wait_for_completion(struct completion *c)
{
	int i;

	for (i = 0; answer == LATE && i < nheld && !c->done; i++) {
		const struct tcs_request *msg = held[i];

		if (container_of(msg, struct rpmh_request, msg)->completion != c)
			continue;
		held[i] = held[--nheld];
		harness_log("late TX done %#x", msg->cmds[0].addr);
		rpmh_tx_done(msg);
	}
	if (!c->done) {
		harness_log("waits forever");
		printf("%s:%s\n", step, line);
		exit(0);
	}
}

int main(int argc, char **argv)
{
	const struct tcs_cmd cmd = { .addr = 0x30010, .data = 3 };
	const struct tcs_cmd batch[] = { { .addr = 0x30010, .data = 3 }, { .addr = 0x30014, .data = 3 } };
	u32 batch_n[] = { 1, 1, 0 };
	int i, ret;

	INIT_LIST_HEAD(&rsc.client.cache);
	INIT_LIST_HEAD(&rsc.client.batch_cache);
	for (i = 1; i < argc; i++) {
		step = argv[i];
		line[0] = '\0';
		nheld = 0;
		answer = strstr(step, "-late") ? LATE : strstr(step, "-never") ? NEVER : AT_ONCE;
		if (!strcmp(step, "write") || !strcmp(step, "write-late") || !strcmp(step, "write-never")) {
			ret = rpmh_write(&client, RPMH_ACTIVE_ONLY_STATE, &cmd, 1);
		} else if (!strcmp(step, "batch") || !strcmp(step, "batch-late")) {
			ret = rpmh_write_batch(&client, RPMH_ACTIVE_ONLY_STATE, batch, batch_n);
		} else {
			fprintf(stderr, "harness: unknown step %s\n", step);
			return 2;
		}
		harness_log("returned %d", ret);
		if (nheld)
			harness_log("the TCS still holds %d", nheld);
		printf("%s:%s\n", step, line);
	}
	return 0;
}
