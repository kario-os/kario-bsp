/* SPDX-License-Identifier: GPL-2.0 */
/*
 * What tests/ufslaneclk/ufs-qcom.c, ufs-qcom.h and ufshcd.c, and their
 * copies in linux-yocto-6.18/, take from the kernel. The definitions under
 * a header's name are that header's at sdm845-mainline's tag
 * sdm845-7.1-rc1-r0, the same at linux-yocto 6.18.54; the rest stands in
 * for the kernel in one thread. The clocks are the harness's, and count.
 */
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef int64_t ktime_t;
typedef int spinlock_t;

#define __iomem
#define BIT(n) (1UL << (n))
#define MAX_ERRNO 4095

#define ERR_PTR(err) ((void *)(long)(err))
#define PTR_ERR(ptr) ((long)(ptr))
#define IS_ERR(ptr) ((unsigned long)(ptr) >= (unsigned long)-MAX_ERRNO)
#define IS_ERR_OR_NULL(ptr) (!(ptr) || IS_ERR(ptr))

struct list_head {
	struct list_head *next, *prev;
};

#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define list_entry(ptr, type, member) container_of(ptr, type, member)
#define list_next_entry(pos, member) list_entry((pos)->member.next, __typeof__(*(pos)), member)
#define list_for_each_entry(pos, head, member)                                   \
	for (pos = list_entry((head)->next, __typeof__(*pos), member);           \
	     &pos->member != (head);                                             \
	     pos = list_next_entry(pos, member))

static inline void INIT_LIST_HEAD(struct list_head *list)
{
	list->next = list->prev = list;
}

static inline int list_empty(const struct list_head *head)
{
	return head->next == head;
}

static inline void list_add_tail(struct list_head *entry, struct list_head *head)
{
	entry->prev = head->prev;
	entry->next = head;
	head->prev->next = entry;
	head->prev = entry;
}

#define scoped_guard(_name, args...) for (int __sg = ((void)(args), 1); __sg; __sg = 0)

static inline ktime_t ktime_get(void)
{
	return 0;
}

#define ktime_sub(a, b) ((a) - (b))

static inline long long ktime_to_us(ktime_t t)
{
	return t / 1000;
}

#define usleep_range(min, max) do { } while (0)

/* The harness's: one line of what happened in a step. */
void harness_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

#define dev_err(dev, fmt, ...) ((void)(dev), harness_log("dev_err " fmt, ##__VA_ARGS__))
#define dev_err_probe(dev, err, fmt, ...) ((void)(dev), harness_log("dev_err_probe " fmt, ##__VA_ARGS__), (int)(err))
#define dev_dbg(dev, fmt, ...) do { if (0) printf(fmt, ##__VA_ARGS__); } while (0)

struct device {
	const char *name;
};

#define has_acpi_companion(dev) ((void)(dev), false)

/* include/linux/clk.h, include/linux/clk-provider.h's counts: the harness's */
struct clk;

struct clk_bulk_data {
	const char *id;
	struct clk *clk;
};

int clk_prepare_enable(struct clk *clk);
void clk_disable_unprepare(struct clk *clk);
int clk_bulk_prepare_enable(int num_clks, const struct clk_bulk_data *clks);
void clk_bulk_disable_unprepare(int num_clks, const struct clk_bulk_data *clks);
int devm_clk_bulk_get_all(struct device *dev, struct clk_bulk_data **clks);
struct clk *devm_clk_get(struct device *dev, const char *id);

/* The PHY's power, the reset GPIO and the interconnect touch no clock here. */
struct phy;
struct gpio_desc;
struct icc_path;
struct reset_control;

struct reset_controller_dev {
	int unused;
};

static inline int phy_power_on(struct phy *phy)
{
	return 0;
}

static inline int phy_power_off(struct phy *phy)
{
	return 0;
}

static inline void gpiod_set_value_cansleep(struct gpio_desc *desc, int value)
{
}

/* include/ufs/unipro.h */
enum {
	FAST_MODE	= 1,
	SLOW_MODE	= 2,
	FASTAUTO_MODE	= 4,
	SLOWAUTO_MODE	= 5,
	UNCHANGED	= 7,
};

/* include/ufs/ufshcd.h */
enum ufs_pm_op {
	UFS_RUNTIME_PM,
	UFS_SYSTEM_PM,
	UFS_SHUTDOWN_PM,
};

enum uic_link_state {
	UIC_LINK_OFF_STATE	= 0, /* Link powered down or disabled */
	UIC_LINK_ACTIVE_STATE	= 1, /* Link is in Fast/Slow/Sleep state */
	UIC_LINK_HIBERN8_STATE	= 2, /* Link is in Hibernate state */
	UIC_LINK_BROKEN_STATE	= 3, /* Link is in broken state */
};

#define ufshcd_is_link_off(hba) ((hba)->uic_link_state == UIC_LINK_OFF_STATE)
#define ufshcd_is_link_active(hba) ((hba)->uic_link_state == \
				    UIC_LINK_ACTIVE_STATE)
#define ufshcd_is_link_hibern8(hba) ((hba)->uic_link_state == \
				    UIC_LINK_HIBERN8_STATE)
#define ufshcd_set_link_off(hba) ((hba)->uic_link_state = UIC_LINK_OFF_STATE)
#define ufshcd_set_link_active(hba) ((hba)->uic_link_state = \
				    UIC_LINK_ACTIVE_STATE)
#define ufshcd_set_link_hibern8(hba) ((hba)->uic_link_state = \
				    UIC_LINK_HIBERN8_STATE)

struct ufs_clk_info {
	struct list_head list;
	struct clk *clk;
	const char *name;
	u32 max_freq;
	u32 min_freq;
	u32 curr_freq;
	bool keep_link_active;
	bool enabled;
};

enum ufs_notify_change_status {
	PRE_CHANGE,
	POST_CHANGE,
};

struct ufs_pa_layer_attr {
	u32 gear_rx;
	u32 gear_tx;
	u32 lane_rx;
	u32 lane_tx;
	u32 pwr_rx;
	u32 pwr_tx;
	u32 hs_rate;
};

enum clk_gating_state {
	CLKS_OFF,
	CLKS_ON,
	REQ_CLKS_OFF,
	REQ_CLKS_ON,
};

static inline bool ufshcd_is_hs_mode(const struct ufs_pa_layer_attr *pwr_info)
{
	return (pwr_info->pwr_rx == FAST_MODE ||
		pwr_info->pwr_rx == FASTAUTO_MODE) &&
		(pwr_info->pwr_tx == FAST_MODE ||
		pwr_info->pwr_tx == FASTAUTO_MODE);
}

/* Of struct ufs_hba, what the excerpts read. */
struct ufs_hba {
	struct device *dev;
	void *priv;
	struct list_head clk_list_head;
	enum uic_link_state uic_link_state;
	struct ufs_pa_layer_attr pwr_info;
	u32 lanes_per_direction;
	struct {
		bool is_initialized;
		spinlock_t lock;
		enum clk_gating_state state;
	} clk_gating;
};

static inline void *ufshcd_get_variant(struct ufs_hba *hba)
{
	return hba->priv;
}

static inline u32 ufshcd_readl(struct ufs_hba *hba, u32 reg)
{
	return 0;
}

static inline void ufshcd_writel(struct ufs_hba *hba, u32 val, u32 reg)
{
}

static inline bool ufshcd_is_clkscaling_supported(struct ufs_hba *hba)
{
	return false;
}

static inline void ufshcd_pm_qos_update(struct ufs_hba *hba, bool on)
{
}

static inline void trace_ufshcd_clk_gating(struct ufs_hba *hba, int state)
{
}

static inline void trace_ufshcd_profile_clk_gating(struct ufs_hba *hba, const char *state, long long us, int err)
{
}

/* Stand-ins for the types struct ufs_qcom_host holds. */
struct ufs_hw_version {
	u16 step;
	u16 minor;
	u8 major;
};

struct ufs_qcom_testbus {
	u8 select_major;
	u8 select_minor;
};

struct ufs_host_params {
	u32 hs_rx_gear;
};
