/*
 * What the kernel's drivers/watchdog/gunyah_wdt.c and qcom_scm's Gunyah
 * watchdog lines (patch 0007) take from the kernel, for building them as a
 * program (qcm6490-gunyah-wdt-test.py): every header gunyah_wdt.c includes
 * is this one. The hypervisor's SMCCC calls, the device tree and the
 * driver core are harness.c's.
 */
#ifndef FAKE_KERNEL_H
#define FAKE_KERNEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

/* The kernel's (asm-generic/errno*.h): libc's <errno.h> would include
 * <linux/errno.h>, which is this header. */
#define ENOMEM			12
#define ENODEV			19
#define EINVAL			22
#define EOPNOTSUPP		95

typedef uint8_t u8;
typedef uint32_t u32;

#define BIT(n)			(1UL << (n))
#define ARRAY_SIZE(a)		(sizeof(a) / sizeof((a)[0]))
#define IS_ENABLED(option)	(option)
#define CONFIG_HAVE_ARM_SMCCC_DISCOVERY 1
#define GFP_KERNEL		0
#define THIS_MODULE		NULL
#define MAX_ERRNO		4095

static inline long PTR_ERR(const void *ptr) { return (long)ptr; }
static inline bool IS_ERR(const void *ptr) { return (unsigned long)ptr >= (unsigned long)-MAX_ERRNO; }

/* include/linux/arm-smccc.h (6.18) */
#define ARM_SMCCC_FAST_CALL	1UL
#define ARM_SMCCC_SMC_32	0
#define ARM_SMCCC_OWNER_VENDOR_HYP 6
#define ARM_SMCCC_CALL_VAL(type, calling_convention, owner, func_num) \
	(((type) << 31) | ((calling_convention) << 30) | \
	 (((owner) & 0x3F) << 24) | ((func_num) & 0xFFFF))

struct arm_smccc_res {
	unsigned long a0, a1, a2, a3;
};

void hyp_smc(unsigned long id, unsigned long arg1, unsigned long arg2, struct arm_smccc_res *res);
#define arm_smccc_1_1_smc(id, arg1, arg2, res) hyp_smc(id, arg1, arg2, res)

/* include/linux/uuid.h */
typedef struct {
	u8 b[16];
} uuid_t;

#define UUID_INIT(a, b, c, d0, d1, d2, d3, d4, d5, d6, d7)			\
((uuid_t)								\
{{ ((a) >> 24) & 0xff, ((a) >> 16) & 0xff, ((a) >> 8) & 0xff, (a) & 0xff, \
   ((b) >> 8) & 0xff, (b) & 0xff,					\
   ((c) >> 8) & 0xff, (c) & 0xff,					\
   (d0), (d1), (d2), (d3), (d4), (d5), (d6), (d7) }})

bool arm_smccc_hypervisor_has_uuid(const uuid_t *uuid);

/* The device tree */
struct device_node {
	const char *compatible;
	const char *status;
};

struct device_node *of_find_compatible_node(struct device_node *from, const char *type, const char *compatible);
bool of_device_is_available(const struct device_node *np);
#define of_node_put(np) do { } while (0)

/* The driver core */
struct device {
	const char *name;
	void *driver_data;
};

struct platform_device {
	const char *name;
	int id;
	struct device dev;
};

struct platform_device_id {
	char name[20];
	unsigned long driver_data;
};

struct dev_pm_ops {
	int (*suspend)(struct device *dev);
	int (*resume)(struct device *dev);
};

#define DEFINE_SIMPLE_DEV_PM_OPS(name, suspend_fn, resume_fn) \
	const struct dev_pm_ops name = { .suspend = suspend_fn, .resume = resume_fn }
#define pm_sleep_ptr(ptr) (ptr)

struct device_driver {
	const char *name;
	const struct dev_pm_ops *pm;
};

struct platform_driver {
	int (*probe)(struct platform_device *pdev);
	void (*remove)(struct platform_device *pdev);
	struct device_driver driver;
	const struct platform_device_id *id_table;
};

struct qcom_scm {
	struct device *dev;
};

struct platform_device *platform_device_register_simple(const char *name, int id, const void *res,
							 unsigned int num);
void platform_device_unregister(struct platform_device *pdev);
int devm_add_action_or_reset(struct device *dev, void (*action)(void *), void *data);

static inline void *devm_kzalloc(struct device *dev, size_t size, int gfp) { return calloc(1, size); }
static inline void platform_set_drvdata(struct platform_device *pdev, void *data) { pdev->dev.driver_data = data; }
static inline void *platform_get_drvdata(const struct platform_device *pdev) { return pdev->dev.driver_data; }
static inline void *dev_get_drvdata(const struct device *dev) { return dev->driver_data; }

#define dev_err(dev, fmt, ...) ((void)(dev), printf("dev_err: " fmt, ##__VA_ARGS__))
#define dev_err_probe(dev, err, fmt, ...) ((void)(dev), printf("dev_err: " fmt, ##__VA_ARGS__), (err))
#define mdelay(ms) do { } while (0)

#define MODULE_DEVICE_TABLE(type, name)
#define MODULE_DESCRIPTION(text)
#define MODULE_LICENSE(text)
#define module_platform_driver(drv) struct platform_driver *harness_driver = &(drv)

/* include/linux/watchdog.h, include/uapi/linux/watchdog.h */
#define WDOG_ACTIVE		0
#define WDIOF_SETTIMEOUT	0x0080
#define WDIOF_MAGICCLOSE	0x0100
#define WDIOF_PRETIMEOUT	0x0200
#define WDIOF_KEEPALIVEPING	0x8000

struct watchdog_device;

struct watchdog_info {
	u32 options;
	u32 firmware_version;
	u8 identity[32];
};

struct watchdog_ops {
	void *owner;
	int (*start)(struct watchdog_device *wdd);
	int (*stop)(struct watchdog_device *wdd);
	int (*ping)(struct watchdog_device *wdd);
	int (*set_timeout)(struct watchdog_device *wdd, unsigned int timeout);
	unsigned int (*get_timeleft)(struct watchdog_device *wdd);
	int (*restart)(struct watchdog_device *wdd, unsigned long action, void *data);
};

struct watchdog_device {
	const struct watchdog_info *info;
	const struct watchdog_ops *ops;
	struct device *parent;
	unsigned int timeout;
	unsigned int pretimeout;
	unsigned int min_timeout;
	unsigned int max_timeout;
	unsigned int max_hw_heartbeat_ms;
	unsigned long status;
	int restart_priority;
};

static inline bool watchdog_active(struct watchdog_device *wdd)
{
	return wdd->status & BIT(WDOG_ACTIVE);
}

static inline void watchdog_set_restart_priority(struct watchdog_device *wdd, int priority)
{
	wdd->restart_priority = priority;
}

int devm_watchdog_register_device(struct device *dev, struct watchdog_device *wdd);

#endif
