/*
 * Probes the kernel's qcom-pon (pon-reason-test.py) on a model of the
 * PMIC's registers, as the OnePlus 6T's pon@800 node: each line the
 * driver logs is printed as the kernel log has it after its level, then
 * what the probe did.
 *     harness compatible [ADDR=VAL]... [--fail=ADDR]
 * ADDR and VAL are hex (a PMIC address, 0x800 being the PON block's
 * base; registers not given read 0); --fail makes reading ADDR fail.
 */
#include "fake-kernel.h"

#include QCOM_PON_C

#define DEVICE "qcom-pon c440000.spmi:pmic@0:pon@800"

static u8 regs[0x10000];
static long fail = -1;
static char reads[1024];
static int writes;
static int reboot_mode = -1;

void dev_printk(const char *level, const struct device *dev, const char *fmt, ...)
{
	va_list ap;

	(void)dev;
	printf("%s %s: ", level, DEVICE);
	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
}

int regmap_read(struct regmap *map, unsigned int reg, unsigned int *val)
{
	size_t n = strlen(reads);

	(void)map;
	snprintf(reads + n, sizeof(reads) - n, "%s%x", n ? " " : "", reg);
	if ((long)reg == fail)
		return -EIO;
	*val = regs[reg & 0xffff];
	return 0;
}

int regmap_update_bits(struct regmap *map, unsigned int reg, unsigned int mask, unsigned int val)
{
	(void)map;
	writes++;
	regs[reg & 0xffff] = (regs[reg & 0xffff] & ~mask) | (val & mask);
	return 0;
}

int devm_reboot_mode_register(struct device *dev, struct reboot_mode_driver *reboot)
{
	(void)dev;
	reboot_mode = (int)container_of(reboot, struct qcom_pon, reboot_mode)->reason_shift;
	return 0;
}

int devm_of_platform_populate(struct device *dev)
{
	(void)dev;
	return 0;
}

int main(int argc, char **argv)
{
	static struct regmap map;
	struct device parent = { .regmap = &map };
	struct device_node node = { .reg = 0x800 };
	struct platform_device pdev = { .dev = { .parent = &parent, .of_node = &node } };
	const struct of_device_id *id;
	int i, ret;

	if (argc < 2) {
		fprintf(stderr, "usage: harness compatible [ADDR=VAL]... [--fail=ADDR]\n");
		return 2;
	}
	for (id = qcom_pon_id_table; id->compatible; id++)
		if (!strcmp(id->compatible, argv[1]))
			break;
	if (!id->compatible) {
		fprintf(stderr, "no such compatible: %s\n", argv[1]);
		return 2;
	}
	pdev.dev.match_data = id->data;
	for (i = 2; i < argc; i++) {
		unsigned int addr, val;

		if (sscanf(argv[i], "--fail=%x", &addr) == 1)
			fail = addr;
		else if (sscanf(argv[i], "%x=%x", &addr, &val) == 2 && addr < 0x10000 && val < 0x100)
			regs[addr] = (u8)val;
		else {
			fprintf(stderr, "bad argument: %s\n", argv[i]);
			return 2;
		}
	}
	ret = qcom_pon_driver.probe(&pdev);
	printf("probe %d; reboot mode %d; writes %d; read %s\n", ret, reboot_mode, writes, reads);
	return 0;
}
