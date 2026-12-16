/*
 * What the kernel's sound/soc/qcom/qdsp6/q6voice.c takes from the kernel
 * and from the other QDSP6 drivers, for building it as a program
 * (q6voice-test.py): every header it includes is this one. The DSP's
 * services are harness.c's fakes, which log each command; work is queued
 * until the harness runs it.
 */
#ifndef FAKE_KERNEL_H
#define FAKE_KERNEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>

typedef uint16_t u16;
typedef uint32_t u32;

#define BIT(n)			(1U << (n))
#define ENOMEM			12
#define ENODEV			19
#define EALREADY		114
#define ETIMEDOUT		110
#define MAX_ERRNO		4095
#define GFP_KERNEL		0
#define container_of(ptr, type, member) \
	((type *)((char *)(ptr) - offsetof(type, member)))

static inline void *ERR_PTR(long error) { return (void *)error; }
static inline long PTR_ERR(const void *ptr) { return (long)ptr; }
static inline bool IS_ERR(const void *ptr)
{
	return (unsigned long)ptr >= (unsigned long)-MAX_ERRNO;
}

#define EXPORT_SYMBOL_GPL(sym)
#define MODULE_AUTHOR(s)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)

struct device { int unused; };

void fake_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define dev_dbg(dev, ...)	((void)(dev))
#define dev_info(dev, ...)	((void)(dev), fake_log("info: " __VA_ARGS__))
#define dev_warn(dev, ...)	((void)(dev), fake_log("warn: " __VA_ARGS__))
#define dev_err(dev, ...)	((void)(dev), fake_log("error: " __VA_ARGS__))

#define kzalloc_obj(obj, gfp)	calloc(1, sizeof(obj))
#define kfree(p)		free(p)
void *devm_kzalloc(struct device *dev, size_t size, int gfp);
int devm_add_action(struct device *dev, void (*action)(void *), void *data);

/* Not recursive: locking a held mutex is a deadlock in the kernel. */
struct mutex { bool held; };
void mutex_init(struct mutex *m);
void mutex_lock(struct mutex *m);
void mutex_unlock(struct mutex *m);
void mutex_destroy(struct mutex *m);

struct work_struct { void (*func)(struct work_struct *work); };
struct delayed_work { struct work_struct work; bool pending; };
struct workqueue_struct;
extern struct workqueue_struct *system_dfl_wq;
#define INIT_DELAYED_WORK(dw, fn) \
	do { (dw)->work.func = (fn); (dw)->pending = false; } while (0)
static inline struct delayed_work *to_delayed_work(struct work_struct *work)
{
	return container_of(work, struct delayed_work, work);
}
unsigned long msecs_to_jiffies(unsigned int ms);
bool mod_delayed_work(struct workqueue_struct *wq, struct delayed_work *dw,
		      unsigned long delay);
bool cancel_delayed_work_sync(struct delayed_work *dw);

#include "q6voice.h"

enum q6voice_service_type {
	Q6VOICE_SERVICE_MVM,
	Q6VOICE_SERVICE_CVP,
	Q6VOICE_SERVICE_CVS,
	Q6VOICE_SERVICE_COUNT
};

struct q6voice_session {
	enum q6voice_service_type type;
};

void q6voice_session_release(struct q6voice_session *s);
int q6afe_get_port_id(int index);
struct q6voice_session *q6mvm_session_create(enum q6voice_path_type path);
int q6mvm_attach(struct q6voice_session *mvm, struct q6voice_session *cvp,
		 bool state);
int q6mvm_start(struct q6voice_session *mvm, bool state);
struct q6voice_session *q6cvp_session_create(enum q6voice_path_type path,
					     u16 tx_port, u16 rx_port,
					     u32 tx_topo, u32 rx_topo);
struct q6voice_session *q6cvp_session_create_v3(enum q6voice_path_type path,
						u16 tx_port, u16 rx_port,
						u32 tx_topo, u32 rx_topo);
int q6cvp_send_channel_info(struct q6voice_session *cvp, bool is_tx);
int q6cvp_send_media_format(struct q6voice_session *cvp, int port_id, bool is_tx);
int q6cvp_topology_commit(struct q6voice_session *cvp);
int q6cvp_enable(struct q6voice_session *cvp, bool state);

#endif
