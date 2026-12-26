/*
 * What the SLIMbus core's messaging and streams, the Qualcomm NGD
 * controller and the WCD934x codec's stream code take from the kernel, for
 * building them as a program (slim-chan-test.py): those of the OnePlus
 * 6T's tag. The values are the kernel's (include/uapi/asm-generic/
 * errno*.h, include/sound/pcm.h, include/uapi/sound/asound.h,
 * include/linux/mod_devicetable.h, include/dt-bindings/sound/
 * qcom,wcd934x.h); the calls are harness.c's fakes.
 */
#ifndef FAKE_KERNEL_H
#define FAKE_KERNEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef uint64_t dma_addr_t;
typedef int32_t dma_cookie_t;
typedef int irqreturn_t;

#define EIO			5
#define ENXIO			6
#define ENOMEM			12
#define EBUSY			16
#define EINVAL			22
#define ENOSPC			28
#define EPROTONOSUPPORT		93
#define ETIMEDOUT		110
#define EALREADY		114
#define EREMOTEIO		121

#define SNDRV_PCM_STREAM_PLAYBACK	0
#define SNDRV_PCM_STREAM_CAPTURE	1
#define SNDRV_PCM_TRIGGER_STOP		0
#define SNDRV_PCM_TRIGGER_START		1
#define SNDRV_PCM_TRIGGER_PAUSE_PUSH	2
#define SNDRV_PCM_TRIGGER_PAUSE_RELEASE	3
#define SNDRV_PCM_TRIGGER_SUSPEND	4
#define SNDRV_PCM_TRIGGER_RESUME	5

#define SLIMBUS_NAME_SIZE	32

#define AIF1_PB			0
#define AIF1_CAP		1
#define AIF2_PB			2
#define AIF2_CAP		3

#define __packed		__attribute__((packed))
#define __iomem
#define BIT(n)			(1UL << (n))
#define GENMASK(h, l)		((~0UL << (l)) & (~0UL >> (63 - (h))))
#define FIELD_PREP(mask, val)	(((val) << __builtin_ctzl(mask)) & (mask))
#define ARRAY_SIZE(a)		(sizeof(a) / sizeof((a)[0]))
#define hweight32(w)		__builtin_popcount(w)
#define container_of(ptr, type, member) \
	((type *)((char *)(ptr) - offsetof(type, member)))
#define container_of_const	container_of
#define EXPORT_SYMBOL_GPL(sym)	extern int fake_export_##sym
#define for_each_set_bit(bit, addr, size) \
	for ((bit) = 0; (bit) < (int)(size); (bit)++) \
		if (!(*(addr) & (1UL << (bit)))) {} else

#define HZ			100
#define msecs_to_jiffies(ms)	(ms)
#define GFP_KERNEL		0
#define GFP_ATOMIC		1
#define DMA_MEM_TO_DEV		1
#define DMA_PREP_INTERRUPT	1
#define IRQF_TRIGGER_HIGH	4
#define IRQ_NONE		0
#define IRQ_HANDLED		1

struct list_head {
	struct list_head *next, *prev;
};

static inline void INIT_LIST_HEAD(struct list_head *l)
{
	l->next = l->prev = l;
}

static inline void list_add_tail(struct list_head *n, struct list_head *head)
{
	n->prev = head->prev;
	n->next = head;
	head->prev->next = n;
	head->prev = n;
}

static inline void list_del(struct list_head *n)
{
	n->prev->next = n->next;
	n->next->prev = n->prev;
	n->next = n->prev = NULL;
}

#define list_entry(ptr, type, member) container_of(ptr, type, member)
#define list_for_each_entry(pos, head, member) \
	for ((pos) = list_entry((head)->next, typeof(*(pos)), member); \
	     &(pos)->member != (head); \
	     (pos) = list_entry((pos)->member.next, typeof(*(pos)), member))

typedef struct { int unused; } spinlock_t;
struct mutex { int unused; };
struct ida { int unused; };
#define spin_lock_init(l)		((void)(l))
#define spin_lock(l)			((void)(l))
#define spin_unlock(l)			((void)(l))
#define spin_lock_irqsave(l, flags)	((void)(l), (flags) = 0)
#define spin_unlock_irqrestore(l, flags) ((void)(l), (void)(flags))
#define mutex_init(m)			((void)(m))
#define mutex_lock(m)			((void)(m))
#define mutex_unlock(m)			((void)(m))

/* Everything the kernel waits for has happened by the time it waits. */
struct completion { unsigned int done; };
#define DECLARE_COMPLETION_ONSTACK(c)	struct completion c = { 0 }

static inline void init_completion(struct completion *c)
{
	c->done = 0;
}

static inline void complete(struct completion *c)
{
	c->done++;
}

static inline unsigned long wait_for_completion_timeout(struct completion *c, unsigned long timeout)
{
	if (!c->done)
		return 0;
	c->done--;
	return timeout ? timeout : 1;
}

struct idr {
	void *ptr[256];
	int next;
};

static inline void idr_init(struct idr *idr)
{
	memset(idr, 0, sizeof(*idr));
}

static inline void *idr_find(struct idr *idr, unsigned long id)
{
	return id < 256 ? idr->ptr[id] : NULL;
}

static inline int idr_alloc_cyclic(struct idr *idr, void *ptr, int start, int end, int gfp)
{
	int n = end - start, i;

	for (i = 0; i < n; i++) {
		int id = start + (idr->next - start + n + i) % n;

		if (!idr->ptr[id]) {
			idr->ptr[id] = ptr;
			idr->next = id + 1;
			return id;
		}
	}
	return -ENOSPC;
}

static inline void *idr_remove(struct idr *idr, unsigned long id)
{
	void *p = idr_find(idr, id);

	if (p)
		idr->ptr[id] = NULL;
	return p;
}

/* pm_usage: the runtime PM votes on the device, as harness.c counts them. */
struct device {
	void *driver_data;
	int pm_usage;
};
struct device_driver { const char *name; };
struct bus_type;
struct module;
struct device_node;
struct slim_device_id;

static inline void *dev_get_drvdata(const struct device *dev)
{
	return dev->driver_data;
}

static inline void dev_set_drvdata(struct device *dev, void *data)
{
	dev->driver_data = data;
}

int pm_runtime_get_sync(struct device *dev);
int pm_runtime_put(struct device *dev);
int pm_runtime_put_autosuspend(struct device *dev);
#define pm_runtime_mark_last_busy(dev)	((void)(dev))
#define pm_runtime_suspended(dev)	((void)(dev), false)

void fake_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define dev_err(dev, ...)		((void)(dev), fake_log("error: " __VA_ARGS__))
#define dev_warn_once(dev, ...)		((void)(dev), fake_log("warning: " __VA_ARGS__))
#define dev_err_probe(dev, err, ...)	((void)(dev), fake_log("error: " __VA_ARGS__), (int)(err))

#define kzalloc_obj(obj, ...)		((typeof(&(obj)))calloc(1, sizeof(obj)))
#define kzalloc_objs(obj, n, ...)	((typeof(&(obj)))calloc((n), sizeof(obj)))
#define kcalloc(n, size, gfp)		calloc((n), (size))
#define kfree(p)			free((void *)(p))
#define devm_kzalloc(dev, size, gfp)	((void)(dev), calloc(1, (size)))
char *fake_kasprintf(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define kasprintf(gfp, ...)		fake_kasprintf(__VA_ARGS__)

static inline void *ERR_PTR(long error)
{
	return (void *)error;
}

static inline long PTR_ERR(const void *ptr)
{
	return (long)ptr;
}

static inline bool IS_ERR(const void *ptr)
{
	return (unsigned long)ptr >= (unsigned long)-4095;
}

/* The bus's manager receives what the controller's TX DMA sends. */
struct dma_chan { int unused; };
struct dma_async_tx_descriptor {
	dma_cookie_t cookie;
	void (*callback)(void *param);
	void *callback_param;
	dma_addr_t buf;
	size_t len;
};
struct dma_async_tx_descriptor *dmaengine_prep_slave_single(struct dma_chan *chan, dma_addr_t buf, size_t len,
							    int dir, unsigned long flags);
dma_cookie_t dmaengine_submit(struct dma_async_tx_descriptor *desc);
void dma_async_issue_pending(struct dma_chan *chan);

struct work_struct { int unused; };
struct workqueue_struct;

static inline bool queue_work(struct workqueue_struct *wq, struct work_struct *work)
{
	return true;
}

static inline u32 readl(const void __iomem *addr)
{
	return 0;
}

static inline void writel(u32 val, void __iomem *addr)
{
}

struct resource;
struct platform_device { struct device dev; };
struct platform_driver { int (*probe)(struct platform_device *pdev); };
void __iomem *devm_platform_get_and_ioremap_resource(struct platform_device *pdev, unsigned int index,
						     struct resource **res);
int platform_get_irq(struct platform_device *pdev, unsigned int num);
int devm_request_irq(struct device *dev, unsigned int irq, irqreturn_t (*handler)(int irq, void *data),
		     unsigned long flags, const char *name, void *data);
int platform_driver_register(struct platform_driver *drv);

struct notifier_block {
	int (*notifier_call)(struct notifier_block *nb, unsigned long action, void *data);
};
void *qcom_register_ssr_notifier(const char *name, struct notifier_block *nb);
int qcom_unregister_ssr_notifier(void *notify, struct notifier_block *nb);

struct pdr_handle;
struct pdr_service;
struct pdr_handle *pdr_handle_alloc(void (*status)(int state, char *service_path, void *priv), void *priv);
struct pdr_service *pdr_add_lookup(struct pdr_handle *pdr, const char *service_name, const char *service_path);
void pdr_handle_release(struct pdr_handle *pdr);

struct qmi_handle { int unused; };
struct sockaddr_qrtr { int unused; };
struct qmi_response_type_v01 { u16 result; u16 error; };

struct snd_soc_component { void *drvdata; };
struct snd_soc_dai {
	int id;
	struct snd_soc_component *component;
};
struct snd_pcm_substream { int stream; };

static inline void *snd_soc_component_get_drvdata(struct snd_soc_component *component)
{
	return component->drvdata;
}

/* The codec's interface registers, which nothing here reads back. */
struct regmap;
int regmap_write(struct regmap *map, unsigned int reg, unsigned int val);
#define WCD934X_SLIM_PGD_RX_PORT_MULTI_CHNL_0(p)	(0x100 + (p))
#define WCD934X_SLIM_PGD_RX_PORT_CFG(p)			(0x200 + (p))
#define WCD934X_SLIM_PGD_TX_PORT_MULTI_CHNL_0(p)	(0x300 + (p))
#define WCD934X_SLIM_PGD_TX_PORT_MULTI_CHNL_1(p)	(0x400 + (p))
#define WCD934X_SLIM_PGD_TX_PORT_CFG(p)			(0x500 + (p))

#endif
