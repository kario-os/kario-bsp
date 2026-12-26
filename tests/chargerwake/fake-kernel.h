/* SPDX-License-Identifier: GPL-2.0 */
/*
 * What tests/chargerwake/linux-yocto-6.18/qcom_battmgr.c takes from the
 * kernel, in one thread. The wakeup calls, the wakeup count and the sysfs
 * file power/wakeup behave as linux-yocto 6.18.54's
 * drivers/base/power/wakeup.c and sysfs.c; a power supply's registration
 * and power_supply_changed() as its drivers/power/supply/power_supply_core.c
 * (charger-wake-test.py checks those lines given the tree), but for the
 * change a registration reports 10 ms later, left out. The rest stands in
 * for the kernel.
 */
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
/* The harness runs on a little-endian host, as the ADSP's messages are. */
typedef uint16_t __le16;
typedef uint32_t __le32;
typedef unsigned long kernel_ulong_t;

#define BIT(n) (1UL << (n))
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define DIV_ROUND_CLOSEST(x, d) (((x) + ((d) / 2)) / (d))
#define MAX_ERRNO 4095
#define ERR_PTR(err) ((void *)(long)(err))
#define PTR_ERR(ptr) ((long)(ptr))
#define IS_ERR(ptr) ((unsigned long)(ptr) >= (unsigned long)-MAX_ERRNO)
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define le32_to_cpu(x) ((u32)(x))
#define cpu_to_le32(x) ((__le32)(x))
#define fallthrough __attribute__((__fallthrough__))
#define HZ 100
#define GFP_KERNEL 0

void harness_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
void harness_vlog(const char *fmt, va_list ap);
#define dev_err(dev, ...) harness_log(__VA_ARGS__)
#define dev_warn(dev, ...) harness_log(__VA_ARGS__)
#define dev_dbg(dev, ...) do { } while (0)

static inline size_t strscpy(char *dst, const char *src, size_t size)
{
	size_t i;

	for (i = 0; i + 1 < size && src[i]; i++)
		dst[i] = src[i];
	dst[i] = 0;
	return i;
}

struct mutex {
	int locked;
};

#define mutex_init(m) ((m)->locked = 0)

static inline void mutex_lock(struct mutex *m)
{
	m->locked++;
}

static inline void mutex_unlock(struct mutex *m)
{
	m->locked--;
}

/* The ADSP's reply completes it before pmic_glink_send() returns. */
struct completion {
	bool done;
};

static inline void init_completion(struct completion *x)
{
	x->done = false;
}

static inline void reinit_completion(struct completion *x)
{
	x->done = false;
}

static inline void complete(struct completion *x)
{
	x->done = true;
}

static inline unsigned long wait_for_completion_timeout(struct completion *x, unsigned long timeout)
{
	return x->done ? timeout : 0;
}

/* The system workqueue, which the harness runs after each step: s2idle
 * does not freeze it. */
struct work_struct;
typedef void (*work_func_t)(struct work_struct *work);

struct work_struct {
	work_func_t func;
	bool pending;
	struct work_struct *next;
};

static struct work_struct *work_queue;

#define INIT_WORK(w, f) do { (w)->func = (f); (w)->pending = false; (w)->next = NULL; } while (0)

static inline bool schedule_work(struct work_struct *work)
{
	struct work_struct **p = &work_queue;

	if (work->pending)
		return false;
	work->pending = true;
	work->next = NULL;
	while (*p)
		p = &(*p)->next;
	*p = work;
	return true;
}

static inline void run_works(void)
{
	while (work_queue) {
		struct work_struct *work = work_queue;

		work_queue = work->next;
		work->pending = false;
		work->func(work);
	}
}

struct fwnode_handle;

struct device_node {
	const char *compatible[4];
};

/* include/linux/pm_wakeup.h's, with the counters the test reads. */
struct wakeup_source {
	char name[96];
	unsigned long active_count;
	unsigned long event_count;
	unsigned long relax_count;
	unsigned long wakeup_count;
	bool active;
};

struct dev_pm_info {
	bool can_wakeup;
	struct wakeup_source *wakeup;
};

struct device {
	char name[96];
	struct device *parent;
	struct device_node *of_node;
	struct dev_pm_info power;
	bool registered;
};

static inline struct fwnode_handle *dev_fwnode(struct device *dev)
{
	return NULL;
}

static inline void *devm_kzalloc(struct device *dev, size_t size, int gfp)
{
	return calloc(1, size);
}

/* The harness never unbinds a driver. */
static inline int devm_add_action_or_reset(struct device *dev, void (*action)(void *), void *data)
{
	return 0;
}

/* include/linux/devm-helpers.h */
static inline int devm_work_autocancel(struct device *dev, struct work_struct *w, work_func_t worker)
{
	INIT_WORK(w, worker);
	return 0;
}

static inline int dev_err_probe(const struct device *dev, int err, const char *fmt, ...)
	__attribute__((format(printf, 3, 4)));

static inline int dev_err_probe(const struct device *dev, int err, const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	harness_vlog(fmt, ap);
	va_end(ap);
	return err;
}

/* wakeup.c's combined_event_count, split: the wakeup events registered
 * (what /sys/power/wakeup_count reads) and those in progress. */
static unsigned int events_registered, events_in_progress;
/* wakeup.c: true from user space's write of /sys/power/wakeup_count (Kario's
 * Shell writes it at each suspend) until the resume. */
static bool events_check_enabled;
/* wakeup.c's: pm_system_wakeup() calls, each ending s2idle. */
static unsigned int pm_abort_suspend;

/* It also calls s2idle_wake(), the only way out of s2idle_enter()'s wait. */
static inline void pm_system_wakeup(void)
{
	pm_abort_suspend++;
}

static inline void wakeup_source_activate(struct wakeup_source *ws)
{
	ws->active = true;
	ws->active_count++;
	events_in_progress++;
}

static inline void wakeup_source_deactivate(struct wakeup_source *ws)
{
	ws->relax_count++;
	if (ws->relax_count != ws->active_count) {
		ws->relax_count--;
		return;
	}
	ws->active = false;
	events_registered++;
	events_in_progress--;
}

static inline void wakeup_source_report_event(struct wakeup_source *ws, bool hard)
{
	ws->event_count++;
	if (events_check_enabled)
		ws->wakeup_count++;
	if (!ws->active)
		wakeup_source_activate(ws);
	if (hard)
		pm_system_wakeup();
}

/* For msec 0, the excerpt's only: active and at once inactive again. */
static inline void pm_wakeup_ws_event(struct wakeup_source *ws, unsigned int msec, bool hard)
{
	if (!ws)
		return;
	if (msec) {
		fprintf(stderr, "harness: no timer for a wakeup event of %u ms\n", msec);
		exit(2);
	}
	wakeup_source_report_event(ws, hard);
	wakeup_source_deactivate(ws);
}

static inline void pm_wakeup_dev_event(struct device *dev, unsigned int msec, bool hard)
{
	if (!dev)
		return;
	pm_wakeup_ws_event(dev->power.wakeup, msec, hard);
}

static inline void pm_wakeup_hard_event(struct device *dev)
{
	pm_wakeup_dev_event(dev, 0, true);
}

static inline void pm_stay_awake(struct device *dev)
{
	if (!dev || !dev->power.wakeup)
		return;
	wakeup_source_report_event(dev->power.wakeup, false);
}

static inline void pm_relax(struct device *dev)
{
	if (!dev || !dev->power.wakeup)
		return;
	if (dev->power.wakeup->active)
		wakeup_source_deactivate(dev->power.wakeup);
}

/* Reading /sys/power/wakeup_count, pm_get_wakeup_count(): it waits while
 * events are in progress, which the works the harness has run end. */
static inline bool pm_get_wakeup_count(unsigned int *count)
{
	*count = events_registered;
	return !events_in_progress;
}

/* Writing it back, pm_save_wakeup_count(): taken if no event came since. */
static inline bool pm_save_wakeup_count(unsigned int count)
{
	events_check_enabled = false;
	if (events_registered == count && !events_in_progress)
		events_check_enabled = true;
	return events_check_enabled;
}

/* For a registered device, wakeup_sysfs_add(): power/wakeup appears. */
static inline void device_set_wakeup_capable(struct device *dev, bool capable)
{
	dev->power.can_wakeup = capable;
}

/* A wakeup source named after the device. */
static inline int device_wakeup_enable(struct device *dev)
{
	struct wakeup_source *ws;

	if (!dev || !dev->power.can_wakeup)
		return -EINVAL;
	if (dev->power.wakeup)
		return -EEXIST;
	ws = calloc(1, sizeof(*ws));
	snprintf(ws->name, sizeof(ws->name), "%s", dev->name);
	dev->power.wakeup = ws;
	return 0;
}

static inline void device_wakeup_disable(struct device *dev)
{
	if (!dev || !dev->power.can_wakeup)
		return;
	free(dev->power.wakeup);
	dev->power.wakeup = NULL;
}

static inline int device_init_wakeup(struct device *dev, bool enable)
{
	if (enable) {
		device_set_wakeup_capable(dev, true);
		return device_wakeup_enable(dev);
	}
	device_wakeup_disable(dev);
	device_set_wakeup_capable(dev, false);
	return 0;
}

static inline void device_disable_wakeup(void *dev)
{
	device_init_wakeup(dev, false);
}

static inline int devm_device_init_wakeup(struct device *dev)
{
	device_init_wakeup(dev, true);
	return devm_add_action_or_reset(dev, device_disable_wakeup, dev);
}

/* sysfs.c's wakeup_show(), NULL where there is no file. */
static inline const char *wakeup_show(struct device *dev)
{
	if (!dev->registered || !dev->power.can_wakeup)
		return NULL;
	return dev->power.wakeup ? "enabled" : "disabled";
}

/* sysfs.c's wakeup_store(): device_set_wakeup_enable(). */
static inline int wakeup_store(struct device *dev, const char *buf)
{
	if (!wakeup_show(dev))
		return -ENOENT;
	if (!strcmp(buf, "enabled"))
		device_wakeup_enable(dev);
	else if (!strcmp(buf, "disabled"))
		device_wakeup_disable(dev);
	else
		return -EINVAL;
	return 0;
}

/* include/linux/mod_devicetable.h */
#define AUXILIARY_NAME_SIZE 40

struct auxiliary_device_id {
	char name[AUXILIARY_NAME_SIZE];
	kernel_ulong_t driver_data;
};

struct of_device_id {
	char name[32];
	char type[32];
	char compatible[128];
	const void *data;
};

/* An entry of matches the device's node is compatible with (the kernel's
 * picks the best of several; the reference phones' node matches none). */
static inline const struct of_device_id *of_match_device(const struct of_device_id *matches,
							 const struct device *dev)
{
	if (!dev->of_node)
		return NULL;
	for (; matches->compatible[0]; matches++)
		for (int i = 0; i < 4 && dev->of_node->compatible[i]; i++)
			if (!strcmp(matches->compatible, dev->of_node->compatible[i]))
				return matches;
	return NULL;
}

/* include/linux/auxiliary_bus.h */
struct auxiliary_device {
	struct device dev;
	const char *name;
	u32 id;
};

struct auxiliary_driver {
	int (*probe)(struct auxiliary_device *auxdev, const struct auxiliary_device_id *id);
	const char *name;
	const struct auxiliary_device_id *id_table;
};

#define MODULE_DEVICE_TABLE(type, name) \
	static const void *const harness_##type##_table __attribute__((unused)) = name
#define module_auxiliary_driver(drv) static struct auxiliary_driver *const harness_driver = &(drv)

/* include/linux/power_supply.h: the types the excerpt names, with the
 * kernel's values, and the properties it and the harness name, in the
 * kernel's order. */
enum power_supply_type {
	POWER_SUPPLY_TYPE_BATTERY = 1,
	POWER_SUPPLY_TYPE_MAINS = 3,
	POWER_SUPPLY_TYPE_USB = 4,
	POWER_SUPPLY_TYPE_WIRELESS = 12,
};

enum power_supply_property {
	POWER_SUPPLY_PROP_STATUS = 0,
	POWER_SUPPLY_PROP_CHARGE_TYPE,
	POWER_SUPPLY_PROP_HEALTH,
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_TECHNOLOGY,
	POWER_SUPPLY_PROP_CYCLE_COUNT,
	POWER_SUPPLY_PROP_VOLTAGE_MAX,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_VOLTAGE_OCV,
	POWER_SUPPLY_PROP_CURRENT_MAX,
	POWER_SUPPLY_PROP_CURRENT_NOW,
	POWER_SUPPLY_PROP_POWER_NOW,
	POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN,
	POWER_SUPPLY_PROP_CHARGE_FULL,
	POWER_SUPPLY_PROP_CHARGE_COUNTER,
	POWER_SUPPLY_PROP_CHARGE_CONTROL_START_THRESHOLD,
	POWER_SUPPLY_PROP_CHARGE_CONTROL_END_THRESHOLD,
	POWER_SUPPLY_PROP_INPUT_CURRENT_LIMIT,
	POWER_SUPPLY_PROP_CAPACITY,
	POWER_SUPPLY_PROP_TEMP,
	POWER_SUPPLY_PROP_TIME_TO_EMPTY_AVG,
	POWER_SUPPLY_PROP_TIME_TO_FULL_AVG,
	POWER_SUPPLY_PROP_USB_TYPE,
	POWER_SUPPLY_PROP_INTERNAL_RESISTANCE,
	POWER_SUPPLY_PROP_STATE_OF_HEALTH,
	POWER_SUPPLY_PROP_MODEL_NAME,
};

struct power_supply_desc {
	const char *name;
	enum power_supply_type type;
};

struct power_supply_config {
	struct fwnode_handle *fwnode;
	void *drv_data;
	char **supplied_to;
	size_t num_supplicants;
	bool no_wakeup_source;
};

struct power_supply {
	const struct power_supply_desc *desc;
	char **supplied_to;
	size_t num_supplicants;
	void *drv_data;
	struct device dev;
	struct work_struct changed_work;
	bool changed;
	/* kobject_uevent(KOBJ_CHANGE) calls: what user space hears */
	unsigned int uevents;
};

#define MAX_SUPPLIES 8

static struct power_supply *supplies[MAX_SUPPLIES];
static int nsupplies;

/* power_supply_changed_work(): user space hears of the change, and the
 * supply's wakeup source is relaxed. */
static inline void power_supply_changed_work(struct work_struct *work)
{
	struct power_supply *psy = container_of(work, struct power_supply, changed_work);

	if (psy->changed) {
		psy->changed = false;
		psy->uevents++;
	}
	if (!psy->changed)
		pm_relax(&psy->dev);
}

static inline void power_supply_changed(struct power_supply *psy)
{
	psy->changed = true;
	pm_stay_awake(&psy->dev);
	schedule_work(&psy->changed_work);
}

/* __power_supply_register(): the supply's device, named after it, a child
 * of the driver's, wakeup-capable and enabled unless the config says not. */
static inline struct power_supply *devm_power_supply_register(struct device *parent,
							      const struct power_supply_desc *desc,
							      const struct power_supply_config *cfg)
{
	struct power_supply *psy;
	int rc;

	if (nsupplies == MAX_SUPPLIES) {
		fprintf(stderr, "harness: too many power supplies\n");
		exit(2);
	}
	psy = calloc(1, sizeof(*psy));
	psy->desc = desc;
	psy->dev.parent = parent;
	if (cfg) {
		psy->drv_data = cfg->drv_data;
		psy->supplied_to = cfg->supplied_to;
		psy->num_supplicants = cfg->num_supplicants;
	}
	snprintf(psy->dev.name, sizeof(psy->dev.name), "%s", desc->name);
	INIT_WORK(&psy->changed_work, power_supply_changed_work);
	psy->dev.registered = true;
	rc = device_init_wakeup(&psy->dev, cfg ? !cfg->no_wakeup_source : true);
	if (rc) {
		free(psy);
		return ERR_PTR(rc);
	}
	supplies[nsupplies++] = psy;
	return psy;
}

/* include/linux/soc/qcom/pdr.h */
#define SERVREG_SERVICE_STATE_DOWN 0x0FFFFFFF
#define SERVREG_SERVICE_STATE_UP 0x1FFFFFFF

/* include/linux/soc/qcom/pmic_glink.h */
struct pmic_glink_client;

#define PMIC_GLINK_OWNER_BATTMGR	32778
#define PMIC_GLINK_REQ_RESP		1
#define PMIC_GLINK_NOTIFY		2

struct pmic_glink_hdr {
	__le32 owner;
	__le32 type;
	__le32 opcode;
};

/* The harness's: the ADSP replies to a request before it returns. */
int pmic_glink_send(struct pmic_glink_client *client, void *data, size_t len);
struct pmic_glink_client *devm_pmic_glink_client_alloc(struct device *dev,
						       unsigned int id,
						       void (*cb)(const void *, size_t, void *),
						       void (*pdr)(void *, int),
						       void *priv);
void pmic_glink_client_register(struct pmic_glink_client *client);
