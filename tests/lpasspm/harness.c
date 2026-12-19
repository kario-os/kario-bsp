/* The QCM6490 phones' LPASS core votes, without a phone: 6.18.54's code
 * (tests/lpasspm/linux-yocto-6.18/, lpass-pm-test.py's excerpts) built over
 * a clock core and a runtime PM core of this file's.
 *
 * Built in: the VA, RX and TX macros' runtime suspend and resume (VA_C,
 * RX_C, TX_C: the excerpts as the test patches them or not); the PM clock
 * code the LPASS LPI pin controller's runtime PM takes with patches
 * 0014-0016 (clock_ops.c); clk_is_enabled_when_prepared() (clk.c); and
 * q6afe's vote clock ops (q6dsp-lpass-clocks.c).
 *
 * A clock is named as the phones' devicetree names it: LPASS_HW_* is one of
 * q6afe's vote clocks, whose prepare is the ADSP's vote (shared: one clock
 * whoever takes it); LPASS_CLK_ID_* one of q6afe's other clocks;
 * lpass_va_macro the VA macro's fsgen output, whose prepare resumes the VA
 * macro and prepares its mclk, as the clock core does for a provider with
 * runtime PM; gate:NAME a clock with enable and disable ops.
 *
 * The LPI pin controller (lpi): with LPI_PM_CLK, as 0014-0016 leave it, its
 * probe adds its clocks to its PM clock list and leaves it runtime
 * suspended, an access resumes it (pm_clk_resume) and its autosuspend
 * suspends it (pm_clk_suspend); without, as 6.18.54 has it, its probe
 * prepares and enables both until removal, and it has no runtime PM.
 *
 *   harness STEP...
 *     probe DEV NAME=CLOCK...  DEV (lpi, va, rx, tx) probes with these clocks
 *     suspend DEV              DEV's runtime suspend (autosuspend's expiry)
 *     resume DEV               DEV's runtime resume
 *     access DEV               a register access or a consumer's use:
 *                              resume, access, put
 *     fail CLOCK               CLOCK's next prepare fails (-EIO)
 *
 * Prints one JSON line per step.
 */
#include <errno.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define GFP_KERNEL 0
#define likely(x) (x)
#define __acquires(x)
#define __releases(x)
#define __acquire(x) ((void)0)
#define __release(x) ((void)0)
#define in_atomic() 0
#define irqs_disabled() 0
#define might_sleep() ((void)0)
#define EXPORT_SYMBOL_GPL(sym) extern typeof(sym) sym
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define IS_ERR(p) ((unsigned long)(p) >= (unsigned long)-4095)
#define ERR_PTR(e) ((void *)(long)(e))
#define kzalloc(size, gfp) calloc(1, size)
#define kstrdup(s, gfp) strdup(s)
#define kfree free

typedef struct { int locked; } spinlock_t;
struct mutex { int locked; };
#define mutex_init(m) ((m)->locked = 0)
#define mutex_lock(m) ((m)->locked++)
#define mutex_unlock(m) ((m)->locked--)
#define spin_lock_irq(l) ((l)->locked++)
#define spin_unlock_irq(l) ((l)->locked--)
#define spin_lock_irqsave(l, f) do { (f) = 0; (l)->locked++; } while (0)
#define spin_unlock_irqrestore(l, f) do { (void)(f); (l)->locked--; } while (0)

struct list_head { struct list_head *next, *prev; };
static void INIT_LIST_HEAD(struct list_head *l) { l->next = l->prev = l; }
static void list_add_tail(struct list_head *n, struct list_head *h)
{
	n->prev = h->prev;
	n->next = h;
	h->prev->next = n;
	h->prev = n;
}
#define list_entry(p, type, member) container_of(p, type, member)
#define list_for_each_entry(pos, head, member) \
	for (pos = list_entry((head)->next, typeof(*pos), member); &pos->member != (head); \
	     pos = list_entry(pos->member.next, typeof(*pos), member))
#define list_for_each_entry_reverse(pos, head, member) \
	for (pos = list_entry((head)->prev, typeof(*pos), member); &pos->member != (head); \
	     pos = list_entry(pos->member.prev, typeof(*pos), member))

/* The step's log: the drivers' errors and the clock core's warnings. */
static char logbuf[16][160];
static int nlog;

static void logf_(const char *fmt, ...)
{
	va_list ap;
	char *s;

	if (nlog == 16)
		return;
	s = logbuf[nlog++];
	va_start(ap, fmt);
	vsnprintf(s, sizeof(logbuf[0]), fmt, ap);
	va_end(ap);
	if (*s && s[strlen(s) - 1] == '\n')
		s[strlen(s) - 1] = 0;
}

struct pm_subsys_data {
	spinlock_t lock;
	unsigned int refcount;
	unsigned int clock_op_might_sleep;
	struct mutex clock_mutex;
	struct list_head clock_list;
};

struct device;
struct dev_pm_ops {
	int (*runtime_suspend)(struct device *dev);
	int (*runtime_resume)(struct device *dev);
	int (*runtime_idle)(struct device *dev);
};
#define RUNTIME_PM_OPS(suspend_fn, resume_fn, idle_fn) \
	.runtime_suspend = suspend_fn, .runtime_resume = resume_fn, .runtime_idle = idle_fn,

struct regmap { bool cache_only, dirty; int syncs; };

struct device {
	const char *name;
	void *driver_data;
	struct { struct pm_subsys_data *subsys_data; } power;
	const struct dev_pm_ops *pm;
	struct regmap regmap;
	bool probed, active;
	int usage;
};

static struct device devices[] = { { .name = "lpi" }, { .name = "va" }, { .name = "rx" }, { .name = "tx" } };
#define NDEV (int)(sizeof(devices) / sizeof(devices[0]))

static struct device *device(const char *name)
{
	for (int i = 0; i < NDEV; i++)
		if (!strcmp(devices[i].name, name))
			return &devices[i];
	fprintf(stderr, "no device %s\n", name);
	exit(2);
}

static void *dev_get_drvdata(struct device *dev) { return dev->driver_data; }
static struct pm_subsys_data *dev_to_psd(struct device *dev) { return dev ? dev->power.subsys_data : NULL; }

#define dev_err(dev, fmt, ...) logf_("%s: " fmt, (dev)->name, ##__VA_ARGS__)
#define dev_dbg(dev, fmt, ...) ((void)(dev))
#define pr_err(fmt, ...) logf_(fmt, ##__VA_ARGS__)

static void regcache_cache_only(struct regmap *map, bool enable) { map->cache_only = enable; }
static void regcache_mark_dirty(struct regmap *map) { map->dirty = true; }
static int regcache_sync(struct regmap *map)
{
	map->dirty = false;
	map->syncs++;
	return 0;
}

/* The runtime PM core: a device's callbacks, its usage count; a suspend
 * refused while it is in use. */
static int rpm_resume(struct device *dev)
{
	int ret = 0;

	if (dev->active)
		return 0;
	if (dev->pm && dev->pm->runtime_resume)
		ret = dev->pm->runtime_resume(dev);
	if (ret)
		return ret;
	dev->active = true;
	return 0;
}

static int rpm_suspend(struct device *dev)
{
	int ret;

	if (!dev->active)
		return 0;
	if (dev->usage) {
		logf_("%s: in use", dev->name);
		return -EBUSY;
	}
	if (!dev->pm || !dev->pm->runtime_suspend) {
		logf_("%s: no runtime PM", dev->name);
		return -ENOSYS;
	}
	ret = dev->pm->runtime_suspend(dev);
	if (!ret)
		dev->active = false;
	return ret;
}

static int pm_runtime_resume_and_get(struct device *dev)
{
	int ret;

	dev->usage++;
	ret = rpm_resume(dev);
	if (ret)
		dev->usage--;
	return ret;
}

static void pm_runtime_put(struct device *dev) { dev->usage--; }

/* The clock core. */
struct clk_core;
struct clk_hw { struct clk_core *core; };
struct clk_ops {
	int (*prepare)(struct clk_hw *hw);
	void (*unprepare)(struct clk_hw *hw);
	int (*enable)(struct clk_hw *hw);
	void (*disable)(struct clk_hw *hw);
	int (*is_enabled)(struct clk_hw *hw);
};
struct clk_core {
	char name[64];
	const struct clk_ops *ops;
	struct clk_hw hw;
	struct clk_core *parent;
	struct device *rpm_dev;
	int prepare_count, enable_count;
	bool fail, on, vote;
};
struct clk { struct clk_core *core; };

static struct clk_core cores[16];
static int ncores;

/* q6afe's vote: the ADSP keeps the LPASS core on while one is held. */
static int clk_vote_q6dsp_block(struct clk_hw *hw)
{
	hw->core->on = true;
	return 0;
}

static void clk_unvote_q6dsp_block(struct clk_hw *hw)
{
	hw->core->on = false;
}

#include Q6DSP_C

static int clk_on(struct clk_hw *hw)
{
	hw->core->on = true;
	return 0;
}

static void clk_off(struct clk_hw *hw)
{
	hw->core->on = false;
}

static const struct clk_ops q6dsp_ops = { .prepare = clk_on, .unprepare = clk_off };
static const struct clk_ops fsgen_ops = { .prepare = clk_on, .unprepare = clk_off };
static const struct clk_ops gate_ops = { .enable = clk_on, .disable = clk_off };

static struct clk_core *core(const char *name)
{
	struct clk_core *c;

	for (int i = 0; i < ncores; i++)
		if (!strcmp(cores[i].name, name))
			return &cores[i];
	c = &cores[ncores++];
	snprintf(c->name, sizeof(c->name), "%s", name);
	c->hw.core = c;
	if (!strncmp(name, "LPASS_HW_", 9)) {
		c->ops = &clk_vote_q6dsp_ops;
		c->vote = true;
	} else if (!strncmp(name, "LPASS_CLK_ID_", 13)) {
		c->ops = &q6dsp_ops;
	} else if (!strcmp(name, "lpass_va_macro")) {
		c->ops = &fsgen_ops;
		c->rpm_dev = device("va");
	} else if (!strncmp(name, "gate:", 5)) {
		c->ops = &gate_ops;
	} else {
		fprintf(stderr, "no clock %s\n", name);
		exit(2);
	}
	return c;
}

static struct clk *clk_get_core(const char *name)
{
	struct clk *clk = calloc(1, sizeof(*clk));

	clk->core = core(name);
	return clk;
}

static struct clk *clk_get(struct device *dev, const char *con_id)
{
	return ERR_PTR(-ENOENT);
}

static void clk_core_unprepare(struct clk_core *c);

static int clk_core_prepare(struct clk_core *c)
{
	int ret;

	if (c->prepare_count == 0) {
		if (c->rpm_dev) {
			ret = pm_runtime_resume_and_get(c->rpm_dev);
			if (ret)
				return ret;
		}
		if (c->parent) {
			ret = clk_core_prepare(c->parent);
			if (ret)
				goto err_rpm;
		}
		if (c->fail) {
			c->fail = false;
			ret = -EIO;
			goto err_parent;
		}
		if (c->ops->prepare) {
			ret = c->ops->prepare(&c->hw);
			if (ret)
				goto err_parent;
		}
	}
	c->prepare_count++;
	return 0;
err_parent:
	if (c->parent)
		clk_core_unprepare(c->parent);
err_rpm:
	if (c->rpm_dev)
		pm_runtime_put(c->rpm_dev);
	return ret;
}

static void clk_core_unprepare(struct clk_core *c)
{
	if (c->prepare_count == 0) {
		logf_("WARN: %s already unprepared", c->name);
		return;
	}
	if (c->prepare_count == 1 && c->enable_count)
		logf_("WARN: %s unprepared while enabled", c->name);
	if (--c->prepare_count > 0)
		return;
	if (c->ops->unprepare)
		c->ops->unprepare(&c->hw);
	if (c->parent)
		clk_core_unprepare(c->parent);
	if (c->rpm_dev)
		pm_runtime_put(c->rpm_dev);
}

static int clk_prepare(struct clk *clk) { return clk ? clk_core_prepare(clk->core) : 0; }
static void clk_unprepare(struct clk *clk) { if (clk) clk_core_unprepare(clk->core); }

static int clk_enable(struct clk *clk)
{
	struct clk_core *c;

	if (!clk)
		return 0;
	c = clk->core;
	if (!c->prepare_count) {
		logf_("WARN: %s enabled unprepared", c->name);
		return -ESHUTDOWN;
	}
	if (c->enable_count++ == 0 && c->ops->enable)
		return c->ops->enable(&c->hw);
	return 0;
}

static void clk_disable(struct clk *clk)
{
	struct clk_core *c;

	if (!clk)
		return;
	c = clk->core;
	if (!c->enable_count) {
		logf_("WARN: %s already disabled", c->name);
		return;
	}
	if (--c->enable_count == 0 && c->ops->disable)
		c->ops->disable(&c->hw);
}

static int clk_prepare_enable(struct clk *clk)
{
	int ret = clk_prepare(clk);

	if (ret)
		return ret;
	ret = clk_enable(clk);
	if (ret)
		clk_unprepare(clk);
	return ret;
}

static void clk_disable_unprepare(struct clk *clk)
{
	clk_disable(clk);
	clk_unprepare(clk);
}

#include CLK_C
#include CLOCK_OPS_C

struct va_macro {
	struct device *dev;
	struct regmap *regmap;
	struct clk *mclk, *npl, *macro, *dcodec;
	bool has_npl_clk;
};
struct rx_macro {
	struct device *dev;
	struct regmap *regmap;
	struct clk *mclk, *npl, *macro, *dcodec, *fsgen;
};
struct tx_macro {
	struct device *dev;
	struct regmap *regmap;
	struct clk *mclk, *npl, *macro, *dcodec, *fsgen;
};

#include VA_C
#include RX_C
#include TX_C

#if LPI_PM_CLK
/* 0014's ops of the SoCs' LPI drivers. */
static const struct dev_pm_ops lpi_pinctrl_pm_ops = {
	RUNTIME_PM_OPS(pm_clk_suspend, pm_clk_resume, NULL)
};
#endif

static const char *clock_arg(int n, char **names, char **clocks, const char *name)
{
	for (int i = 0; i < n; i++)
		if (!strcmp(names[i], name))
			return clocks[i];
	return NULL;
}

static struct clk *macro_clk(int n, char **names, char **clocks, const char *name)
{
	const char *c = clock_arg(n, names, clocks, name);

	return c ? clk_get_core(c) : NULL;
}

/* A macro's probe as 6.18.54's: its clocks prepared and enabled (macro,
 * dcodec, mclk, npl, fsgen), its registers written, runtime PM enabled with
 * the device active. */
static int probe_macro(struct device *dev, int n, char **names, char **clocks)
{
	struct clk *macro = macro_clk(n, names, clocks, "macro");
	struct clk *dcodec = macro_clk(n, names, clocks, "dcodec");
	struct clk *mclk = macro_clk(n, names, clocks, "mclk");
	struct clk *npl = macro_clk(n, names, clocks, "npl");
	struct clk *fsgen = macro_clk(n, names, clocks, "fsgen");
	struct clk *all[] = { macro, dcodec, mclk, npl, fsgen };
	int ret = 0, i;

	if (!strcmp(dev->name, "va")) {
		struct va_macro *va = calloc(1, sizeof(*va));

		*va = (struct va_macro){ dev, &dev->regmap, mclk, npl, macro, dcodec, npl != NULL };
		dev->driver_data = va;
		dev->pm = &va_macro_pm_ops;
		core("lpass_va_macro")->parent = mclk->core;
	} else if (!strcmp(dev->name, "rx")) {
		struct rx_macro *rx = calloc(1, sizeof(*rx));

		*rx = (struct rx_macro){ dev, &dev->regmap, mclk, npl, macro, dcodec, fsgen };
		dev->driver_data = rx;
		dev->pm = &rx_macro_pm_ops;
	} else {
		struct tx_macro *tx = calloc(1, sizeof(*tx));

		*tx = (struct tx_macro){ dev, &dev->regmap, mclk, npl, macro, dcodec, fsgen };
		dev->driver_data = tx;
		dev->pm = &tx_macro_pm_ops;
	}
	for (i = 0; i < 5; i++) {
		ret = clk_prepare_enable(all[i]);
		if (ret)
			break;
	}
	if (ret) {
		dev_err(dev, "probe failed: %d", ret);
		while (i--)
			clk_disable_unprepare(all[i]);
		dev->driver_data = NULL;
		dev->pm = NULL;
		return ret;
	}
	dev->probed = dev->active = true;
	return 0;
}

static int probe_lpi(struct device *dev, int n, char **names, char **clocks)
{
	struct clk *clks[] = { macro_clk(n, names, clocks, "core"), macro_clk(n, names, clocks, "audio") };
	int ret = 0;

#if LPI_PM_CLK
	struct pm_subsys_data *psd = calloc(1, sizeof(*psd));

	psd->refcount = 1;
	dev->power.subsys_data = psd;
	pm_clk_init(dev);
	for (int i = 0; i < 2; i++) {
		ret = pm_clk_add_clk(dev, clks[i]);
		if (ret)
			return ret;
	}
	dev->pm = &lpi_pinctrl_pm_ops;
	dev->active = false;
#else
	ret = clk_prepare_enable(clks[0]);
	if (ret)
		return ret;
	ret = clk_prepare_enable(clks[1]);
	if (ret) {
		clk_disable_unprepare(clks[0]);
		return ret;
	}
	dev->active = true;
#endif
	dev->probed = true;
	return ret;
}

static void print_state(const char *step, int rc)
{
	printf("{\"step\": \"%s\", \"rc\": %d, \"votes\": {", step, rc);
	for (int i = 0, k = 0; i < ncores; i++)
		if (cores[i].vote)
			printf("%s\"%s\": %s", k++ ? ", " : "", cores[i].name, cores[i].on ? "true" : "false");
	printf("}, \"clocks\": {");
	for (int i = 0; i < ncores; i++)
		printf("%s\"%s\": {\"prepare\": %d, \"enable\": %d}", i ? ", " : "", cores[i].name,
		       cores[i].prepare_count, cores[i].enable_count);
	printf("}, \"devices\": {");
	for (int i = 0, k = 0; i < NDEV; i++) {
		struct device *d = &devices[i];

		if (!d->probed)
			continue;
		printf("%s\"%s\": {\"active\": %s, \"usage\": %d, \"cache_only\": %s, \"dirty\": %s, \"syncs\": %d}",
		       k++ ? ", " : "", d->name, d->active ? "true" : "false", d->usage,
		       d->regmap.cache_only ? "true" : "false", d->regmap.dirty ? "true" : "false", d->regmap.syncs);
	}
	printf("}, \"log\": [");
	for (int i = 0; i < nlog; i++)
		printf("%s\"%s\"", i ? ", " : "", logbuf[i]);
	printf("]}\n");
	nlog = 0;
}

static bool is_step(const char *s)
{
	return !strcmp(s, "probe") || !strcmp(s, "suspend") || !strcmp(s, "resume") ||
	       !strcmp(s, "access") || !strcmp(s, "fail");
}

int main(int argc, char **argv)
{
	for (int i = 1; i < argc;) {
		const char *op = argv[i];
		char step[64];
		int rc = 0;

		if (i + 1 >= argc || !is_step(op)) {
			fprintf(stderr, "bad step at %s\n", op);
			return 2;
		}
		snprintf(step, sizeof(step), "%s %s", op, argv[i + 1]);
		if (!strcmp(op, "probe")) {
			struct device *dev = device(argv[i + 1]);
			char *names[8], *clocks[8];
			int n = 0;

			for (i += 2; i < argc && !is_step(argv[i]) && n < 8; i++) {
				char *eq = strchr(argv[i], '=');

				if (!eq) {
					fprintf(stderr, "bad clock %s\n", argv[i]);
					return 2;
				}
				*eq = 0;
				names[n] = argv[i];
				clocks[n++] = eq + 1;
			}
			rc = !strcmp(dev->name, "lpi") ? probe_lpi(dev, n, names, clocks) : probe_macro(dev, n, names, clocks);
		} else {
			if (!strcmp(op, "suspend")) {
				rc = rpm_suspend(device(argv[i + 1]));
			} else if (!strcmp(op, "resume")) {
				rc = rpm_resume(device(argv[i + 1]));
			} else if (!strcmp(op, "access")) {
				struct device *dev = device(argv[i + 1]);

				rc = pm_runtime_resume_and_get(dev);
				if (!rc)
					pm_runtime_put(dev);
			} else {
				core(argv[i + 1])->fail = true;
			}
			i += 2;
		}
		print_state(step, rc);
	}
	return 0;
}
