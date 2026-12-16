/*
 * Runs gunyah_wdt.c (GUNYAH_WDT_C) and qcom_scm's Gunyah watchdog lines
 * (SCM_C) against a Gunyah whose watchdog answers as the driver's comments
 * and its resume fix's message say: CONTROL with bit 1 set enables (bit 0;
 * its count starts) or disables it, and disabling one that is not enabled
 * is GUNYAH_ERROR_ARG_INVAL; SET_TIME takes milliseconds, those above 0x8000
 * reserved; PING restarts the count; STATUS gives the milliseconds since
 * the last ping. Calls outside the vendor hypervisor range, or all of them
 * with --no-service, are unimplemented (-1).
 *
 *   harness [--hyp=<uuid>|--hyp=none] [--no-service] [--node=<compatible>:<status|->]... step...
 *
 * --hyp is the UUID the hypervisor answers ARM_SMCCC_VENDOR_HYP_CALL_UID
 * with; each --node a device tree node (- for one without a status). Steps,
 * one output line each after the driver's messages: scm (qcom_scm's probe
 * part), probe (the driver core binds the device scm registered to the
 * driver whose id_table names it), open, settimeout:<s> (the watchdog
 * core's: refused where watchdog_timeout_invalid() says), ping, elapse:<ms>,
 * suspend, resume, close (a magic close), timeleft, restart.
 */
#include "fake-kernel.h"

#include <string.h>

#include GUNYAH_WDT_C
#include SCM_C

#define VENDOR_HYP_FAST32 0x86000000UL
#define RESERVED_MS 0x8000UL

static struct {
	uuid_t uuid;
	bool has_uuid;
	bool service;
	bool enabled;
	bool reset;
	unsigned long bark_ms, bite_ms, since_ping_ms;
} hyp = { .service = true };

static struct device_node nodes[8];
static int n_nodes;
static struct platform_device *registered;
static struct watchdog_device *wdd;

void hyp_smc(unsigned long id, unsigned long arg1, unsigned long arg2, struct arm_smccc_res *res)
{
	long ret = 0;

	memset(res, 0, sizeof(*res));
	if (!hyp.service || (id & ~0xFFFFUL) != VENDOR_HYP_FAST32) {
		res->a0 = (unsigned long)-1L;
		return;
	}
	switch (id & 0xFFFF) {
	case 0x0005:
		if (!(arg1 & BIT(1)) || (arg1 & ~3UL) || (!(arg1 & BIT(0)) && !hyp.enabled)) {
			ret = 1;
		} else {
			if ((arg1 & BIT(0)) && !hyp.enabled)
				hyp.since_ping_ms = 0;
			hyp.enabled = arg1 & BIT(0);
		}
		break;
	case 0x0006:
		res->a2 = hyp.since_ping_ms;
		break;
	case 0x0007:
		hyp.since_ping_ms = 0;
		break;
	case 0x0008:
		if (!arg1 || !arg2 || arg1 > RESERVED_MS || arg2 > RESERVED_MS || arg1 > arg2) {
			ret = 1;
		} else {
			hyp.bark_ms = arg1;
			hyp.bite_ms = arg2;
		}
		break;
	default:
		ret = -1;
	}
	res->a0 = (unsigned long)ret;
	if (hyp.enabled && hyp.since_ping_ms >= hyp.bite_ms)
		hyp.reset = true;
}

bool arm_smccc_hypervisor_has_uuid(const uuid_t *uuid)
{
	return hyp.has_uuid && !memcmp(uuid->b, hyp.uuid.b, sizeof(uuid->b));
}

struct device_node *of_find_compatible_node(struct device_node *from, const char *type, const char *compatible)
{
	for (int i = 0; i < n_nodes; i++)
		if (!strcmp(nodes[i].compatible, compatible))
			return &nodes[i];
	return NULL;
}

/* drivers/of/base.c's __of_device_is_available() (6.18) */
bool of_device_is_available(const struct device_node *np)
{
	if (!np)
		return false;
	return !np->status || !strcmp(np->status, "okay") || !strcmp(np->status, "ok");
}

struct platform_device *platform_device_register_simple(const char *name, int id, const void *res,
							 unsigned int num)
{
	registered = calloc(1, sizeof(*registered));
	registered->name = name;
	registered->id = id;
	registered->dev.name = name;
	return registered;
}

void platform_device_unregister(struct platform_device *pdev)
{
	if (pdev == registered)
		registered = NULL;
}

int devm_add_action_or_reset(struct device *dev, void (*action)(void *), void *data)
{
	return 0;
}

int devm_watchdog_register_device(struct device *dev, struct watchdog_device *w)
{
	wdd = w;
	return 0;
}

static bool parse_uuid(const char *s, uuid_t *u)
{
	for (int i = 0; i < 16; i++) {
		unsigned int byte;

		if (*s == '-')
			s++;
		if (sscanf(s, "%2x", &byte) != 1)
			return false;
		u->b[i] = byte;
		s += 2;
	}
	return !*s;
}

static void state(const char *step, int rc)
{
	printf("%s: rc %d", step, rc);
	if (wdd)
		printf("; %s, bite %lu ms", hyp.enabled ? "enabled" : "disabled", hyp.bite_ms);
	if (hyp.reset)
		printf("; reset");
	printf("\n");
}

static int step(const char *s)
{
	struct platform_driver *drv = harness_driver;
	unsigned int n = 0;
	int rc = 0;

	if (!strcmp(s, "scm")) {
		struct device scm_dev = { .name = "qcom_scm" };
		struct qcom_scm scm = { .dev = &scm_dev };

		qcom_scm_gunyah_wdt_init(&scm);
		printf("scm: %s\n", registered ? registered->name : "none");
		return 0;
	}
	if (!strcmp(s, "probe")) {
		if (!registered || strcmp(registered->name, drv->id_table[0].name)) {
			printf("probe: no device for %s\n", drv->id_table[0].name);
			return 0;
		}
		rc = drv->probe(registered);
		printf("probe: rc %d", rc);
		if (wdd)
			printf("; %s, min %u s, max %u s, timeout %u s, options %#x, %s",
			       (const char *)wdd->info->identity, wdd->min_timeout, wdd->max_timeout, wdd->timeout,
			       (unsigned int)wdd->info->options, hyp.enabled ? "enabled" : "disabled");
		printf("\n");
		return 0;
	}
	if (!wdd) {
		fprintf(stderr, "%s: no watchdog device\n", s);
		return 1;
	}
	if (!strcmp(s, "open")) {
		rc = wdd->ops->start(wdd);
		if (!rc)
			wdd->status |= BIT(WDOG_ACTIVE);
	} else if (sscanf(s, "settimeout:%u", &n) == 1) {
		if (n < wdd->min_timeout || (!wdd->max_hw_heartbeat_ms && wdd->max_timeout && n > wdd->max_timeout))
			rc = -EINVAL;
		else
			rc = wdd->ops->set_timeout(wdd, n);
	} else if (!strcmp(s, "ping")) {
		rc = wdd->ops->ping(wdd);
	} else if (sscanf(s, "elapse:%u", &n) == 1) {
		hyp.since_ping_ms += n;
		if (hyp.enabled && hyp.since_ping_ms >= hyp.bite_ms)
			hyp.reset = true;
	} else if (!strcmp(s, "suspend")) {
		rc = drv->driver.pm->suspend(&registered->dev);
	} else if (!strcmp(s, "resume")) {
		rc = drv->driver.pm->resume(&registered->dev);
	} else if (!strcmp(s, "close")) {
		rc = wdd->ops->stop(wdd);
		if (!rc)
			wdd->status &= ~BIT(WDOG_ACTIVE);
	} else if (!strcmp(s, "timeleft")) {
		rc = wdd->ops->get_timeleft(wdd);
	} else if (!strcmp(s, "restart")) {
		rc = wdd->ops->restart(wdd, 0, NULL);
	} else {
		fprintf(stderr, "unknown step %s\n", s);
		return 1;
	}
	state(s, rc);
	return 0;
}

int main(int argc, char **argv)
{
	bool own_nodes = false;
	int i;

	nodes[n_nodes++] = (struct device_node){ "qcom,kpss-wdt", "reserved" };
	for (i = 1; i < argc && !strncmp(argv[i], "--", 2); i++) {
		char *colon;

		if (!strcmp(argv[i], "--no-service")) {
			hyp.service = false;
		} else if (!strcmp(argv[i], "--hyp=none")) {
			hyp.has_uuid = false;
		} else if (!strncmp(argv[i], "--hyp=", 6)) {
			if (!parse_uuid(argv[i] + 6, &hyp.uuid)) {
				fprintf(stderr, "bad uuid %s\n", argv[i] + 6);
				return 2;
			}
			hyp.has_uuid = true;
		} else if (!strncmp(argv[i], "--node=", 7) && (colon = strrchr(argv[i], ':')) && n_nodes < 8) {
			if (!own_nodes)
				n_nodes = 0;
			own_nodes = true;
			*colon = 0;
			nodes[n_nodes++] = (struct device_node){ argv[i] + 7, strcmp(colon + 1, "-") ? colon + 1 : NULL };
		} else {
			fprintf(stderr, "unknown option %s\n", argv[i]);
			return 2;
		}
	}
	for (; i < argc; i++)
		if (step(argv[i]))
			return 1;
	return 0;
}
