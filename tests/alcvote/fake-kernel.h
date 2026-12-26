/* SPDX-License-Identifier: GPL-2.0 */
/*
 * What tests/alcvote/bcm-voter.c and rpmh.c take from the kernel. The
 * definitions under a header's name are that header's at sdm845-mainline's
 * tag sdm845-7.1-rc1-r0; the rest stands in for the kernel in one thread.
 */
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef uint16_t __le16;
typedef uint32_t __le32;
typedef int spinlock_t;

#define GFP_KERNEL 0
#define GFP_ATOMIC 0
#define EPROBE_DEFER 517
#define MAX_ERRNO 4095

#define BITS_PER_LONG (8 * (int)sizeof(long))
#define BIT(n) (1UL << (n))
#define GENMASK(h, l) (((~0UL) - (1UL << (l)) + 1) & (~0UL >> (BITS_PER_LONG - 1 - (h))))
#define max(a, b) ((a) > (b) ? (a) : (b))
#define do_div(n, base) ({ u32 __base = (base); u32 __rem = (n) % __base; (n) /= __base; __rem; })

static inline u32 u32_encode_bits(u32 v, u32 field)
{
	return (v & (field / (field & -field))) * (field & -field);
}

#define ERR_PTR(err) ((void *)(long)(err))
#define PTR_ERR(ptr) ((long)(ptr))
#define IS_ERR(ptr) ((unsigned long)(ptr) >= (unsigned long)-MAX_ERRNO)

#define kzalloc(size, gfp) calloc(1, (size))
#define kzalloc_obj(obj, gfp) ((__typeof__(obj) *)calloc(1, sizeof(obj)))
#define devm_kzalloc(dev, size, gfp) calloc(1, (size))

/* A function: rpmh_tx_done() has a local named free. */
static inline void kfree(const void *p)
{
	free((void *)p);
}

struct list_head {
	struct list_head *next, *prev;
};

#define LIST_HEAD(name) struct list_head name = { &(name), &(name) }
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define list_entry(ptr, type, member) container_of(ptr, type, member)
#define list_next_entry(pos, member) list_entry((pos)->member.next, __typeof__(*(pos)), member)
#define list_for_each_entry(pos, head, member)                                   \
	for (pos = list_entry((head)->next, __typeof__(*pos), member);           \
	     &pos->member != (head);                                             \
	     pos = list_next_entry(pos, member))
#define list_for_each_entry_safe(pos, n, head, member)                           \
	for (pos = list_entry((head)->next, __typeof__(*pos), member),           \
	     n = list_next_entry(pos, member);                                   \
	     &pos->member != (head);                                             \
	     pos = n, n = list_next_entry(n, member))

static inline void INIT_LIST_HEAD(struct list_head *list)
{
	list->next = list->prev = list;
}

static inline int list_empty(const struct list_head *head)
{
	return head->next == head;
}

static inline int list_is_last(const struct list_head *list, const struct list_head *head)
{
	return list->next == head;
}

static inline void list_add_tail(struct list_head *entry, struct list_head *head)
{
	entry->prev = head->prev;
	entry->next = head;
	head->prev->next = entry;
	head->prev = entry;
}

static inline void list_del_init(struct list_head *entry)
{
	entry->prev->next = entry->next;
	entry->next->prev = entry->prev;
	INIT_LIST_HEAD(entry);
}

/* qcom_icc_bcm_voter_commit()'s; the harness never commits. */
static inline void list_sort(void *priv, struct list_head *head,
			     int (*cmp)(void *, const struct list_head *, const struct list_head *))
{
	abort();
}

struct mutex {
	int unused;
};

#define DEFINE_MUTEX(name) struct mutex name
#define mutex_init(m) ((void)(m))
#define mutex_lock(m) ((void)(m))
#define mutex_unlock(m) ((void)(m))
#define spin_lock_irqsave(l, flags) ((void)(l), (flags) = 0)
#define spin_unlock_irqrestore(l, flags) ((void)(l), (void)(flags))
#define spin_trylock(l) ((void)(l), 1)
#define spin_unlock(l) ((void)(l))
#define lockdep_assert_irqs_disabled() do { } while (0)

struct completion {
	int done;
};

#define DECLARE_COMPLETION_ONSTACK(name) struct completion name = { 0 }
#define msecs_to_jiffies(ms) ((unsigned long)(ms))

static inline void init_completion(struct completion *c)
{
	c->done = 0;
}

static inline void complete(struct completion *c)
{
	c->done = 1;
}

/* The harness's RSC answers before rpmh_write() waits, or never. */
static inline unsigned long wait_for_completion_timeout(struct completion *c, unsigned long timeout)
{
	return c->done ? timeout : 0;
}

#define WARN_ON(cond) ({ int __ret = !!(cond); if (__ret) fprintf(stderr, "WARN_ON at %s:%d\n", __FILE__, __LINE__); __ret; })

/* The harness's: one line of what happened in a step. */
void harness_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));

#define pr_err(fmt, ...) harness_log("pr_err " fmt, ##__VA_ARGS__)
#define pr_debug(fmt, ...) do { if (0) printf(fmt, ##__VA_ARGS__); } while (0)
#define dev_err(dev, fmt, ...) ((void)(dev), harness_log("dev_err " fmt, ##__VA_ARGS__))

struct device_node {
	const char *name;
};

struct device {
	struct device *parent;
	struct device_node *of_node;
	void *driver_data;
};

struct platform_device {
	struct device dev;
};

struct of_device_id {
	const char *compatible;
};

struct device_driver {
	const char *name;
	const struct of_device_id *of_match_table;
};

struct platform_driver {
	int (*probe)(struct platform_device *pdev);
	struct device_driver driver;
};

#define dev_get_drvdata(dev) ((dev)->driver_data)
#define of_node_put(np) ((void)(np))
#define EXPORT_SYMBOL_GPL(sym) extern int harness_module_info
#define MODULE_DEVICE_TABLE(type, name) extern int harness_module_info
#define MODULE_AUTHOR(s) extern int harness_module_info
#define MODULE_DESCRIPTION(s) extern int harness_module_info
#define MODULE_LICENSE(s) extern int harness_module_info
#define module_platform_driver(drv) struct platform_driver *harness_driver = &(drv)

/* SDM845's voter node has no properties; of_bcm_voter_get() is the
 * providers', which the harness does not run. */
static inline int of_property_read_u32(const struct device_node *np, const char *propname, u32 *out)
{
	return -EINVAL;
}

static inline int of_property_match_string(const struct device_node *np, const char *propname,
					   const char *string)
{
	return -ENODATA;
}

static inline struct device_node *of_parse_phandle(const struct device_node *np, const char *name, int index)
{
	return NULL;
}

/* include/dt-bindings/interconnect/qcom,icc.h */
#define QCOM_ICC_BUCKET_AMC		0
#define QCOM_ICC_BUCKET_WAKE		1
#define QCOM_ICC_BUCKET_SLEEP		2
#define QCOM_ICC_NUM_BUCKETS		3

#define QCOM_ICC_TAG_AMC		(1 << QCOM_ICC_BUCKET_AMC)
#define QCOM_ICC_TAG_WAKE		(1 << QCOM_ICC_BUCKET_WAKE)
#define QCOM_ICC_TAG_SLEEP		(1 << QCOM_ICC_BUCKET_SLEEP)
#define QCOM_ICC_TAG_ACTIVE_ONLY	(QCOM_ICC_TAG_AMC | QCOM_ICC_TAG_WAKE)

/* include/soc/qcom/tcs.h */
#define MAX_RPMH_PAYLOAD	16

enum rpmh_state {
	RPMH_SLEEP_STATE,
	RPMH_WAKE_ONLY_STATE,
	RPMH_ACTIVE_ONLY_STATE,
};

struct tcs_cmd {
	u32 addr;
	u32 data;
	u32 wait;
};

struct tcs_request {
	enum rpmh_state state;
	u32 wait_for_compl;
	u32 num_cmds;
	struct tcs_cmd *cmds;
};

#define BCM_TCS_CMD_COMMIT_MASK		BIT(30)
#define BCM_TCS_CMD_VALID_MASK		BIT(29)
#define BCM_TCS_CMD_VOTE_MASK		GENMASK(13, 0)
#define BCM_TCS_CMD_VOTE_Y_MASK		GENMASK(13, 0)
#define BCM_TCS_CMD_VOTE_X_MASK		GENMASK(27, 14)

#define BCM_TCS_CMD(commit, valid, vote_x, vote_y)		\
	(u32_encode_bits(commit, BCM_TCS_CMD_COMMIT_MASK) |	\
	u32_encode_bits(valid, BCM_TCS_CMD_VALID_MASK) |	\
	u32_encode_bits(vote_x, BCM_TCS_CMD_VOTE_X_MASK) |	\
	u32_encode_bits(vote_y, BCM_TCS_CMD_VOTE_Y_MASK))

/* include/soc/qcom/rpmh.h, include/soc/qcom/cmd-db.h */
int rpmh_write(const struct device *dev, enum rpmh_state state,
	       const struct tcs_cmd *cmd, u32 n);
int rpmh_write_async(const struct device *dev, enum rpmh_state state,
		     const struct tcs_cmd *cmd, u32 n);
int rpmh_write_batch(const struct device *dev, enum rpmh_state state,
		     const struct tcs_cmd *cmd, u32 *n);
void rpmh_invalidate(const struct device *dev);
u32 cmd_db_read_addr(const char *resource_id);

/* drivers/soc/qcom/rpmh-internal.h; of struct rsc_drv only its client */
struct rpmh_request {
	struct tcs_request msg;
	struct tcs_cmd cmd[MAX_RPMH_PAYLOAD];
	struct completion *completion;
	const struct device *dev;
	bool needs_free;
};

struct rpmh_ctrlr {
	struct list_head cache;
	spinlock_t cache_lock;
	bool dirty;
	struct list_head batch_cache;
};

struct rsc_drv {
	struct rpmh_ctrlr client;
};

int rpmh_rsc_send_data(struct rsc_drv *drv, const struct tcs_request *msg);
int rpmh_rsc_write_ctrl_data(struct rsc_drv *drv,
			     const struct tcs_request *msg);
void rpmh_rsc_invalidate(struct rsc_drv *drv);
void rpmh_rsc_write_next_wakeup(struct rsc_drv *drv);

void rpmh_tx_done(const struct tcs_request *msg);
int rpmh_flush(struct rpmh_ctrlr *ctrlr);

/* drivers/interconnect/qcom/icc-rpmh.h */
struct icc_node;
struct qcom_icc_qosbox;

struct bcm_db {
	__le32 unit;
	__le16 width;
	u8 vcd;
	u8 reserved;
};

#define MAX_LINKS		128
#define MAX_BCMS		64
#define MAX_BCM_PER_NODE	3
#define MAX_VCD			10

struct qcom_icc_node {
	const char *name;
	struct icc_node *node;
	u16 num_links;
	u16 channels;
	u16 buswidth;
	u64 sum_avg[QCOM_ICC_NUM_BUCKETS];
	u64 max_peak[QCOM_ICC_NUM_BUCKETS];
	struct qcom_icc_bcm *bcms[MAX_BCM_PER_NODE];
	size_t num_bcms;
	const struct qcom_icc_qosbox *qosbox;
	struct qcom_icc_node *link_nodes[];
};

struct qcom_icc_bcm {
	const char *name;
	u32 type;
	u32 addr;
	u64 vote_x[QCOM_ICC_NUM_BUCKETS];
	u64 vote_y[QCOM_ICC_NUM_BUCKETS];
	u64 vote_scale;
	u32 enable_mask;
	bool dirty;
	bool keepalive;
	struct bcm_db aux_data;
	struct list_head list;
	struct list_head ws_list;
	size_t num_nodes;
	struct qcom_icc_node *nodes[];
};
