/*
 * What tests/ponreason/qcom-pon.c takes from the kernel (its own
 * <linux/...> includes are empty files the test makes, but errno.h, which
 * the C library's needs too; the compiler includes this first). The
 * regmap is the harness's model of the PMIC.
 */
#ifndef FAKE_KERNEL_H
#define FAKE_KERNEL_H

#include <errno.h>
#include <stdbool.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;

#define BIT(n) (1U << (n))
#define GENMASK(h, l) (((~0U) << (l)) & (~0U >> (31 - (h))))
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define GFP_KERNEL 0

struct regmap {
	int unused;
};

struct device_node {
	u32 reg;
};

struct device {
	struct device *parent;
	struct device_node *of_node;
	const void *match_data;
	struct regmap *regmap;
	void *drvdata;
};

struct platform_device {
	struct device dev;
};

struct of_device_id {
	const char *compatible;
	const void *data;
};

struct device_driver {
	const char *name;
	const struct of_device_id *of_match_table;
};

struct platform_driver {
	int (*probe)(struct platform_device *pdev);
	struct device_driver driver;
};

struct reboot_mode_driver {
	struct device *dev;
	int (*write)(struct reboot_mode_driver *reboot, unsigned int magic);
};

#define MODULE_DEVICE_TABLE(type, name)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)
#define module_platform_driver(drv)

/* The harness's. */
void dev_printk(const char *level, const struct device *dev, const char *fmt, ...)
	__attribute__((format(printf, 3, 4)));
int regmap_read(struct regmap *map, unsigned int reg, unsigned int *val);
int regmap_update_bits(struct regmap *map, unsigned int reg, unsigned int mask, unsigned int val);
int devm_reboot_mode_register(struct device *dev, struct reboot_mode_driver *reboot);
int devm_of_platform_populate(struct device *dev);

#define dev_err(dev, ...) dev_printk("err", dev, __VA_ARGS__)
#define dev_warn(dev, ...) dev_printk("warn", dev, __VA_ARGS__)
#define dev_info(dev, ...) dev_printk("info", dev, __VA_ARGS__)

static inline void *devm_kzalloc(struct device *dev, size_t size, int gfp)
{
	(void)dev;
	(void)gfp;
	return calloc(1, size);
}

static inline struct regmap *dev_get_regmap(struct device *dev, const char *name)
{
	(void)name;
	return dev->regmap;
}

static inline int of_property_read_u32(const struct device_node *np, const char *name, u32 *out)
{
	if (strcmp(name, "reg"))
		return -EINVAL;
	*out = np->reg;
	return 0;
}

static inline const void *of_device_get_match_data(const struct device *dev)
{
	return dev->match_data;
}

static inline void platform_set_drvdata(struct platform_device *pdev, void *data)
{
	pdev->dev.drvdata = data;
}

static inline int scnprintf(char *buf, size_t size, const char *fmt, ...)
{
	va_list ap;
	int n;

	if (!size)
		return 0;
	va_start(ap, fmt);
	n = vsnprintf(buf, size, fmt, ap);
	va_end(ap);
	return n < 0 ? 0 : (size_t)n >= size ? (int)size - 1 : n;
}

static inline long strscpy(char *dst, const char *src, size_t size)
{
	size_t n = strlen(src);

	if (n >= size)
		return -E2BIG;
	memcpy(dst, src, n + 1);
	return n;
}

#endif
