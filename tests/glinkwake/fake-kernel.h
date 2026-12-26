/* SPDX-License-Identifier: GPL-2.0 */
/*
 * What tests/glinkwake/linux-yocto-6.18/qcom_glink_native.c takes from the
 * kernel, in one thread. The wakeup calls and the sysfs file power/wakeup
 * behave as linux-yocto 6.18.54's drivers/base/power/wakeup.c and sysfs.c
 * (glink-wake-test.py checks those lines given the tree); the rest stands
 * in for the kernel.
 */
#include <assert.h>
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
/* The harness runs on a little-endian host, as GLINK's FIFOs are. */
typedef uint16_t __le16;
typedef uint32_t __le32;
typedef int spinlock_t;

#define __packed __attribute__((packed))
#define BIT(n) (1UL << (n))
#define ALIGN(x, a) (((x) + (a) - 1) & ~((size_t)(a) - 1))
#define MAX_ERRNO 4095
#define ERR_PTR(err) ((void *)(long)(err))
#define PTR_ERR(ptr) ((long)(ptr))
#define IS_ERR(ptr) ((unsigned long)(ptr) >= (unsigned long)-MAX_ERRNO)
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define le16_to_cpu(x) ((u16)(x))
#define le32_to_cpu(x) ((u32)(x))
#define cpu_to_le16(x) ((__le16)(x))
#define cpu_to_le32(x) ((__le32)(x))

/* include/uapi/linux/stddef.h */
#define __struct_group(TAG, NAME, ATTRS, MEMBERS...) \
	union {                                       \
		struct { MEMBERS } ATTRS;             \
		struct TAG { MEMBERS } ATTRS NAME;    \
	} ATTRS

struct list_head {
	struct list_head *next, *prev;
};

static inline void INIT_LIST_HEAD(struct list_head *list)
{
	list->next = list->prev = list;
}

static inline void list_add_tail(struct list_head *new, struct list_head *head)
{
	new->prev = head->prev;
	new->next = head;
	head->prev->next = new;
	head->prev = new;
}

#define spin_lock(lock) ((void)(lock))
#define spin_unlock(lock) ((void)(lock))
#define spin_lock_irqsave(lock, flags) do { (void)(lock); (flags) = 0; } while (0)
#define spin_unlock_irqrestore(lock, flags) do { (void)(lock); (void)(flags); } while (0)

struct mutex {
	int locked;
};

typedef struct {
	int waiters;
} wait_queue_head_t;

struct completion {
	bool done;
};

static inline void complete_all(struct completion *x)
{
	x->done = true;
}

struct work_struct {
	int scheduled;
};

static inline bool schedule_work(struct work_struct *work)
{
	work->scheduled++;
	return true;
}

struct kref {
	int refcount;
};

static inline int kref_put(struct kref *kref, void (*release)(struct kref *kref))
{
	if (--kref->refcount)
		return 0;
	release(kref);
	return 1;
}

/* An idr: ids and their pointers, few enough to search. */
#define IDR_SLOTS 64

struct idr {
	int n;
	unsigned long ids[IDR_SLOTS];
	void *ptrs[IDR_SLOTS];
};

static inline void *idr_find(const struct idr *idr, unsigned long id)
{
	for (int i = 0; i < idr->n; i++)
		if (idr->ids[i] == id)
			return idr->ptrs[i];
	return NULL;
}

static inline int idr_alloc(struct idr *idr, void *ptr, int start, int end, int gfp)
{
	for (long id = start; end <= 0 || id < end; id++) {
		if (idr_find(idr, id))
			continue;
		if (idr->n == IDR_SLOTS)
			return -ENOSPC;
		idr->ids[idr->n] = id;
		idr->ptrs[idr->n++] = ptr;
		return id;
	}
	return -ENOSPC;
}

static inline void *idr_remove(struct idr *idr, unsigned long id)
{
	for (int i = 0; i < idr->n; i++) {
		if (idr->ids[i] == id) {
			void *ptr = idr->ptrs[i];

			idr->n--;
			idr->ids[i] = idr->ids[idr->n];
			idr->ptrs[i] = idr->ptrs[idr->n];
			return ptr;
		}
	}
	return NULL;
}

static inline void *idr_get_next(struct idr *idr, int *nextid)
{
	int best = -1;

	for (int i = 0; i < idr->n; i++)
		if (idr->ids[i] >= (unsigned long)*nextid && (best < 0 || idr->ids[i] < idr->ids[best]))
			best = i;
	if (best < 0)
		return NULL;
	*nextid = idr->ids[best];
	return idr->ptrs[best];
}

#define idr_for_each_entry(idr, entry, id) \
	for (id = 0; ((entry) = idr_get_next(idr, &(id))) != NULL; id += 1U)

#define GFP_KERNEL 0
#define GFP_ATOMIC 1
#define kzalloc(size, gfp) calloc(1, (size))
#define kmalloc(size, gfp) malloc(size)
#define kfree(ptr) free(ptr)
#define strscpy(dst, src) snprintf((dst), sizeof(dst), "%s", (src))

void harness_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define dev_err(dev, ...) harness_log(__VA_ARGS__)
#define dev_dbg(dev, ...) do { } while (0)

struct device_node {
	const char *name;
};

/* include/linux/pm_wakeup.h's, with the counters the test reads. */
struct wakeup_source {
	char name[96];
	unsigned long event_count;
	unsigned long wakeup_count;
};

struct dev_pm_info {
	bool can_wakeup;
	struct wakeup_source *wakeup;
};

struct device {
	char name[96];
	struct device *parent;
	struct device_node *of_node;
	void (*release)(struct device *dev);
	struct dev_pm_info power;
	bool registered;
};

/* wakeup.c: true while a suspend is under way, after user space wrote
 * /sys/power/wakeup_count (Kario's Shell does at each suspend). */
static bool events_check_enabled;
/* wakeup.c's: pm_system_wakeup() calls, each ending s2idle. */
static unsigned int pm_abort_suspend;

static inline void pm_system_wakeup(void)
{
	pm_abort_suspend++;
}

/* wakeup.c's wakeup_source_report_event() for msec 0: active and at once
 * inactive again. */
static inline void pm_wakeup_ws_event(struct wakeup_source *ws, unsigned int msec, bool hard)
{
	if (!ws)
		return;
	ws->event_count++;
	if (events_check_enabled)
		ws->wakeup_count++;
	if (hard)
		pm_system_wakeup();
}

/* For a registered device, wakeup_sysfs_add(): power/wakeup appears. */
static inline void device_set_wakeup_capable(struct device *dev, bool capable)
{
	dev->power.can_wakeup = capable;
}

/* sysfs.c's wakeup_show(), NULL where there is no file. */
static inline const char *wakeup_show(struct device *dev)
{
	if (!dev->registered || !dev->power.can_wakeup)
		return NULL;
	return dev->power.wakeup ? "enabled" : "disabled";
}

/* sysfs.c's wakeup_store(): device_set_wakeup_enable() registers a wakeup
 * source named after the device. */
static inline int wakeup_store(struct device *dev, const char *buf)
{
	if (!wakeup_show(dev))
		return -ENOENT;
	if (!strcmp(buf, "enabled")) {
		if (!dev->power.wakeup) {
			dev->power.wakeup = calloc(1, sizeof(*dev->power.wakeup));
			snprintf(dev->power.wakeup->name, sizeof(dev->power.wakeup->name), "%s", dev->name);
		}
	} else if (!strcmp(buf, "disabled")) {
		free(dev->power.wakeup);
		dev->power.wakeup = NULL;
	} else {
		return -EINVAL;
	}
	return 0;
}

/* include/linux/rpmsg.h */
#define RPMSG_NAME_SIZE 32
#define RPMSG_ADDR_ANY 0xFFFFFFFF

struct rpmsg_device;
struct rpmsg_endpoint_ops;
struct qcom_glink_pipe;

struct rpmsg_device_ops {
	int (*announce_create)(struct rpmsg_device *rpdev);
};

typedef int (*rpmsg_rx_cb_t)(struct rpmsg_device *, void *, int, void *, u32);
typedef int (*rpmsg_flowcontrol_cb_t)(struct rpmsg_device *, void *, bool);

struct rpmsg_device_id {
	char name[RPMSG_NAME_SIZE];
};

struct rpmsg_endpoint {
	struct rpmsg_device *rpdev;
	rpmsg_rx_cb_t cb;
	rpmsg_flowcontrol_cb_t flow_cb;
	void *priv;
	const struct rpmsg_endpoint_ops *ops;
};

struct rpmsg_device {
	struct device dev;
	struct rpmsg_device_id id;
	u32 src;
	u32 dst;
	struct rpmsg_endpoint *ept;
	const struct rpmsg_device_ops *ops;
};

#define to_rpmsg_device(d) container_of(d, struct rpmsg_device, dev)

/* rpmsg_core.c's name, "%s.%s.%d.%d"; the harness makes it fail on demand. */
int rpmsg_register_device(struct rpmsg_device *rpdev);
