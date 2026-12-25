// SPDX-License-Identifier: GPL-2.0
/*
 * Runs qcom_battmgr of linux-yocto 6.18.54 (charger-wake-test.py) on
 * pmic_glink's auxiliary device "power-supply", with the wakeup core, the
 * wakeup count, power/wakeup and the power supply core as drivers/base/power
 * and drivers/power/supply have them, and the ADSP's battery manager
 * replying to each request at once. Each step does what the kernel does and
 * prints, as a line of JSON, what was logged, pm_system_wakeup()'s calls
 * (each one ends s2idle), the wakeup count a read would return, whether the
 * system is suspended, the battery manager's variant, the requests the
 * driver sent and the value a read returned, each device (the battery
 * manager's and its power supplies') with power/wakeup (null without the
 * file) and its wakeup source's counts, and each power supply's type,
 * device and uevents.
 *     harness step...
 * probe COMPATIBLES   pmic_glink's device, its node compatible with these
 *                     (one argument, a space between two), adds its
 *                     auxiliary device and qcom_battmgr probes it;
 *                     pmic_glink tells it the ADSP's charger service is up
 * write DEV VALUE     user space writes VALUE into DEV's power/wakeup
 * count               user space reads /sys/power/wakeup_count
 * suspend             user space writes the count it read back (Kario's
 *                     Shell does at each suspend); if the kernel takes it,
 *                     the system enters s2idle, where the ADSP's interrupt
 *                     still runs GLINK's receive path, and pmic_glink's
 * resume              the system resumed
 * notify CODE         the ADSP sends notification CODE (BATTMGR_NOTIFICATION)
 * read SUPPLY PROP    user space reads PROP of SUPPLY (bat: capacity,
 *                     voltage_now, current_now, charge_full or temp; usb or
 *                     wls: online): the driver asks the ADSP, which replies
 * After each step the system workqueue runs.
 */
#include "fake-kernel.h"

struct qcom_battmgr;
struct qcom_battmgr_message;

/* qcom_battmgr.c's own, outside the excerpt: the variants' power supplies,
 * named as there, and what the SM8350 variant does not run. */
static const struct power_supply_desc sc8280xp_bat_psy_desc = { "qcom-battmgr-bat", POWER_SUPPLY_TYPE_BATTERY };
static const struct power_supply_desc x1e80100_bat_psy_desc = { "qcom-battmgr-bat", POWER_SUPPLY_TYPE_BATTERY };
static const struct power_supply_desc sm8350_bat_psy_desc = { "qcom-battmgr-bat", POWER_SUPPLY_TYPE_BATTERY };
static const struct power_supply_desc sm8550_bat_psy_desc = { "qcom-battmgr-bat", POWER_SUPPLY_TYPE_BATTERY };
static const struct power_supply_desc sc8280xp_ac_psy_desc = { "qcom-battmgr-ac", POWER_SUPPLY_TYPE_MAINS };
static const struct power_supply_desc sc8280xp_usb_psy_desc = { "qcom-battmgr-usb", POWER_SUPPLY_TYPE_USB };
static const struct power_supply_desc sm8350_usb_psy_desc = { "qcom-battmgr-usb", POWER_SUPPLY_TYPE_USB };
static const struct power_supply_desc sc8280xp_wls_psy_desc = { "qcom-battmgr-wls", POWER_SUPPLY_TYPE_WIRELESS };
static const struct power_supply_desc sm8350_wls_psy_desc = { "qcom-battmgr-wls", POWER_SUPPLY_TYPE_WIRELESS };
static int qcom_battmgr_charge_control_thresholds_init(struct qcom_battmgr *battmgr);
static void qcom_battmgr_sc8280xp_callback(struct qcom_battmgr *battmgr,
					   const struct qcom_battmgr_message *resp, size_t len);

#include BATTMGR_C

#define MAX_CLIENTS 4
#define MAX_LOG 16
#define MAX_REQUESTS 16

struct pmic_glink_client {
	unsigned int id;
	void (*cb)(const void *data, size_t len, void *priv);
	void (*pdr)(void *priv, int state);
	void *priv;
	bool registered;
};

static struct pmic_glink_client clients[MAX_CLIENTS];
static int nclients;
static struct device_node glink_node;
static struct device glink_dev = { .name = "pmic-glink", .of_node = &glink_node, .registered = true };
static struct auxiliary_device ps_aux;
static char logs[MAX_LOG][160];
static int nlogs;
static unsigned int requests[MAX_REQUESTS];
static int nrequests;
static bool suspended;
static unsigned int count;
static bool have_read;
static long read_value;

/* Kario's pmic-glink node names no nvmem cell, so no charge limit. */
static int qcom_battmgr_charge_control_thresholds_init(struct qcom_battmgr *battmgr)
{
	return 0;
}

static void qcom_battmgr_sc8280xp_callback(struct qcom_battmgr *battmgr,
					   const struct qcom_battmgr_message *resp, size_t len)
{
	harness_log("the SC8280XP variant's callback");
}

void harness_vlog(const char *fmt, va_list ap)
{
	if (nlogs == MAX_LOG)
		return;
	vsnprintf(logs[nlogs], sizeof(logs[nlogs]), fmt, ap);
	logs[nlogs][strcspn(logs[nlogs], "\n")] = 0;
	nlogs++;
}

void harness_log(const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	harness_vlog(fmt, ap);
	va_end(ap);
}

/* What the ADSP's battery manager has: the battery at 57 %, 3.85 V, 120 mA
 * out, 4.4 Ah when full, 25 degrees; no charger. */
static u32 adsp_property(unsigned int opcode, unsigned int property)
{
	if (opcode != BATTMGR_BAT_PROPERTY_GET)
		return 0;
	switch (property) {
	case BATT_CAPACITY:
		return 5700;
	case BATT_VOLT_NOW:
		return 3850000;
	case BATT_CURR_NOW:
		return (u32)-120000;
	case BATT_CHG_FULL:
		return 4400000;
	case BATT_TEMP:
		return 2500;
	}
	return 0;
}

/* pmic_glink_rpmsg_callback(): each registered client whose id is the
 * message's owner gets it, from GLINK's receive path. */
static void adsp_send(const void *data, size_t len)
{
	const struct pmic_glink_hdr *hdr = data;

	for (int i = 0; i < nclients; i++)
		if (clients[i].registered && clients[i].id == le32_to_cpu(hdr->owner))
			clients[i].cb(data, len, clients[i].priv);
}

int pmic_glink_send(struct pmic_glink_client *client, void *data, size_t len)
{
	const struct qcom_battmgr_property_request *req = data;
	unsigned int opcode = le32_to_cpu(req->hdr.opcode);
	struct qcom_battmgr_message resp = {
		.hdr.owner = req->hdr.owner,
		.hdr.type = cpu_to_le32(PMIC_GLINK_REQ_RESP),
		.hdr.opcode = req->hdr.opcode,
	};
	size_t payload = sizeof(resp.intval);

	if (nrequests < MAX_REQUESTS)
		requests[nrequests++] = opcode;
	switch (opcode) {
	case BATTMGR_REQUEST_NOTIFICATION:
		payload = sizeof(__le32);
		break;
	case BATTMGR_BAT_PROPERTY_GET:
	case BATTMGR_USB_PROPERTY_GET:
	case BATTMGR_WLS_PROPERTY_GET:
		resp.intval.property = req->property;
		resp.intval.value = cpu_to_le32(adsp_property(opcode, le32_to_cpu(req->property)));
		break;
	default:
		harness_log("the ADSP has no reply to %#x", opcode);
		return 0;
	}
	adsp_send(&resp, sizeof(resp.hdr) + payload);
	return 0;
}

struct pmic_glink_client *devm_pmic_glink_client_alloc(struct device *dev,
						       unsigned int id,
						       void (*cb)(const void *, size_t, void *),
						       void (*pdr)(void *, int),
						       void *priv)
{
	struct pmic_glink_client *client;

	if (nclients == MAX_CLIENTS)
		return ERR_PTR(-ENOMEM);
	client = &clients[nclients++];
	client->id = id;
	client->cb = cb;
	client->pdr = pdr;
	client->priv = priv;
	return client;
}

/* On the client list, and told the state: up, the ADSP's charger service
 * running and its channel open. */
void pmic_glink_client_register(struct pmic_glink_client *client)
{
	client->registered = true;
	client->pdr(client->priv, SERVREG_SERVICE_STATE_UP);
}

/* What qcom_battmgr_probe() made, its client's. */
static struct qcom_battmgr *probed(void)
{
	return nclients ? clients[0].priv : NULL;
}

/* pmic_glink_add_aux_device(pg, &pg->ps_aux, "power-supply"), its id left
 * 0, named by __auxiliary_device_add() after KBUILD_MODNAME, pmic_glink;
 * the driver whose id table names "pmic_glink.power-supply" binds it. */
static void probe(char *compatibles)
{
	char *save = NULL;
	char match[AUXILIARY_NAME_SIZE];
	int n = 0, ret;

	for (char *c = strtok_r(compatibles, " ", &save); c && n < 4; c = strtok_r(NULL, " ", &save))
		glink_node.compatible[n++] = c;
	ps_aux.name = "power-supply";
	ps_aux.dev.parent = &glink_dev;
	ps_aux.dev.of_node = &glink_node;
	snprintf(ps_aux.dev.name, sizeof(ps_aux.dev.name), "%s.%s.%d", "pmic_glink", ps_aux.name, (int)ps_aux.id);
	ps_aux.dev.registered = true;
	snprintf(match, sizeof(match), "%s.%s", "pmic_glink", ps_aux.name);
	if (strcmp(harness_driver->id_table[0].name, match)) {
		harness_log("no driver for %s", ps_aux.dev.name);
		return;
	}
	ret = harness_driver->probe(&ps_aux, &harness_driver->id_table[0]);
	if (ret)
		harness_log("qcom_battmgr_probe returned %d", ret);
}

static struct device *device_named(const char *name)
{
	if (ps_aux.dev.registered && !strcmp(ps_aux.dev.name, name))
		return &ps_aux.dev;
	for (int i = 0; i < nsupplies; i++)
		if (!strcmp(supplies[i]->dev.name, name))
			return &supplies[i]->dev;
	fprintf(stderr, "harness: no device %s\n", name);
	exit(2);
}

static void adsp_notify(unsigned int code)
{
	struct {
		struct pmic_glink_hdr hdr;
		__le32 notification;
	} msg = {
		.hdr.owner = cpu_to_le32(PMIC_GLINK_OWNER_BATTMGR),
		.hdr.type = cpu_to_le32(PMIC_GLINK_NOTIFY),
		.hdr.opcode = cpu_to_le32(BATTMGR_NOTIFICATION),
		.notification = cpu_to_le32(code),
	};

	adsp_send(&msg, sizeof(msg));
}

/* What the power supply core's get_property asks the driver first for the
 * SM8350 variant: an update of the property from the ADSP. */
static void read_property(const char *supply, const char *prop)
{
	static const struct {
		const char *supply, *prop;
		enum power_supply_property psp;
	} props[] = {
		{ "bat", "capacity", POWER_SUPPLY_PROP_CAPACITY },
		{ "bat", "voltage_now", POWER_SUPPLY_PROP_VOLTAGE_NOW },
		{ "bat", "current_now", POWER_SUPPLY_PROP_CURRENT_NOW },
		{ "bat", "charge_full", POWER_SUPPLY_PROP_CHARGE_FULL },
		{ "bat", "temp", POWER_SUPPLY_PROP_TEMP },
		{ "usb", "online", POWER_SUPPLY_PROP_ONLINE },
		{ "wls", "online", POWER_SUPPLY_PROP_ONLINE },
	};
	struct qcom_battmgr *bm = probed();
	size_t i;
	int ret;

	for (i = 0; i < ARRAY_SIZE(props); i++)
		if (!strcmp(props[i].supply, supply) && !strcmp(props[i].prop, prop))
			break;
	if (i == ARRAY_SIZE(props) || !bm) {
		fprintf(stderr, "harness: no %s %s to read\n", supply, prop);
		exit(2);
	}
	if (!strcmp(supply, "bat"))
		ret = qcom_battmgr_bat_sm8350_update(bm, props[i].psp);
	else if (!strcmp(supply, "usb"))
		ret = qcom_battmgr_usb_sm8350_update(bm, props[i].psp);
	else
		ret = qcom_battmgr_wls_sm8350_update(bm, props[i].psp);
	if (ret) {
		harness_log("reading %s %s: %d", supply, prop, ret);
		return;
	}
	switch (props[i].psp) {
	case POWER_SUPPLY_PROP_CAPACITY:
		read_value = bm->status.percent;
		break;
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		read_value = bm->status.voltage_now;
		break;
	case POWER_SUPPLY_PROP_CURRENT_NOW:
		read_value = bm->status.current_now;
		break;
	case POWER_SUPPLY_PROP_CHARGE_FULL:
		read_value = bm->info.last_full_capacity;
		break;
	case POWER_SUPPLY_PROP_TEMP:
		read_value = bm->status.temperature;
		break;
	default:
		read_value = !strcmp(supply, "usb") ? bm->usb.online : bm->wireless.online;
		break;
	}
	have_read = true;
}

static void json_str(const char *s)
{
	putchar('"');
	for (; *s; s++) {
		if (*s == '"' || *s == '\\')
			putchar('\\');
		putchar(*s);
	}
	putchar('"');
}

static void json_str_or_null(const char *s)
{
	if (s)
		json_str(s);
	else
		printf("null");
}

static const char *variant_name(enum qcom_battmgr_variant variant)
{
	switch (variant) {
	case QCOM_BATTMGR_SC8280XP:
		return "SC8280XP";
	case QCOM_BATTMGR_SM8350:
		return "SM8350";
	case QCOM_BATTMGR_SM8550:
		return "SM8550";
	case QCOM_BATTMGR_X1E80100:
		return "X1E80100";
	}
	return "?";
}

static const char *type_name(enum power_supply_type type)
{
	switch (type) {
	case POWER_SUPPLY_TYPE_BATTERY:
		return "Battery";
	case POWER_SUPPLY_TYPE_MAINS:
		return "Mains";
	case POWER_SUPPLY_TYPE_USB:
		return "USB";
	case POWER_SUPPLY_TYPE_WIRELESS:
		return "Wireless";
	}
	return "?";
}

static void print_device(struct device *dev, bool first)
{
	struct wakeup_source *ws = dev->power.wakeup;

	printf("%s", first ? "" : ", ");
	json_str(dev->name);
	printf(": {\"wakeup\": ");
	json_str_or_null(wakeup_show(dev));
	printf(", \"events\": %lu, \"wakeup_count\": %lu, \"active\": %s}", ws ? ws->event_count : 0,
	       ws ? ws->wakeup_count : 0, ws && ws->active ? "true" : "false");
}

static void print_state(const char *step)
{
	struct qcom_battmgr *bm = probed();

	printf("{\"step\": ");
	json_str(step);
	printf(", \"wakeups\": %u, \"count\": %u, \"suspended\": %s, \"variant\": ", pm_abort_suspend,
	       events_registered, suspended ? "true" : "false");
	json_str_or_null(bm ? variant_name(bm->variant) : NULL);
	printf(", \"requests\": [");
	for (int i = 0; i < nrequests; i++)
		printf("%s\"%#x\"", i ? ", " : "", requests[i]);
	printf("], \"read\": ");
	if (have_read)
		printf("%ld", read_value);
	else
		printf("null");
	printf(", \"devices\": {");
	if (ps_aux.dev.registered)
		print_device(&ps_aux.dev, true);
	for (int i = 0; i < nsupplies; i++)
		print_device(&supplies[i]->dev, !ps_aux.dev.registered && !i);
	printf("}, \"supplies\": {");
	for (int i = 0; i < nsupplies; i++) {
		printf("%s", i ? ", " : "");
		json_str(supplies[i]->dev.name);
		printf(": {\"type\": ");
		json_str(type_name(supplies[i]->desc->type));
		printf(", \"device\": ");
		json_str(supplies[i]->dev.parent->name);
		printf(", \"uevents\": %u}", supplies[i]->uevents);
	}
	printf("}, \"log\": [");
	for (int i = 0; i < nlogs; i++) {
		printf("%s", i ? ", " : "");
		json_str(logs[i]);
	}
	printf("]}\n");
	nlogs = 0;
	nrequests = 0;
	have_read = false;
}

static char *arg(char **argv, int argc, int i)
{
	if (i >= argc) {
		fprintf(stderr, "harness: %s needs more arguments\n", argv[i - 1]);
		exit(2);
	}
	return argv[i];
}

int main(int argc, char **argv)
{
	for (int i = 1; i < argc; i++) {
		const char *step = argv[i];

		if (!strcmp(step, "probe")) {
			probe(arg(argv, argc, ++i));
		} else if (!strcmp(step, "write")) {
			const char *name = arg(argv, argc, ++i);
			int ret = wakeup_store(device_named(name), arg(argv, argc, ++i));

			if (ret)
				harness_log("%s: writing power/wakeup: %s", name, strerror(-ret));
		} else if (!strcmp(step, "count")) {
			if (!pm_get_wakeup_count(&count))
				harness_log("reading wakeup_count: events in progress");
		} else if (!strcmp(step, "suspend")) {
			if (pm_save_wakeup_count(count))
				suspended = true;
			else
				harness_log("writing wakeup_count: %s", strerror(EINVAL));
		} else if (!strcmp(step, "resume")) {
			suspended = false;
			events_check_enabled = false;
		} else if (!strcmp(step, "notify")) {
			adsp_notify(strtoul(arg(argv, argc, ++i), NULL, 0));
		} else if (!strcmp(step, "read")) {
			const char *supply = arg(argv, argc, ++i);

			read_property(supply, arg(argv, argc, ++i));
		} else {
			fprintf(stderr, "harness: unknown step %s\n", step);
			return 2;
		}
		run_works();
		print_state(step);
	}
	return 0;
}
