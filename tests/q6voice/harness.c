/*
 * Drives the kernel's q6voice.c (q6voice-test.py) through a call, as the
 * OnePlus 6T's sound card does: q6voiced opens the voice PCM (capture,
 * then playback), UCM sequences write the voice mixer controls (each a
 * q6voice_set_port of q6voice-dai.c), q6voiced closes the PCM. Prints the
 * DSP's commands a step at a time; the work q6voice.c queues runs only
 * when a step says so, as if its delay had passed.
 */
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include "fake-kernel.h"

#define SLIMBUS_0_RX		2
#define SLIMBUS_0_TX		3
#define QUATERNARY_MI2S_RX	22
#define PATH			Q6VOICE_PATH_VOICEMMODE1

struct workqueue_struct *system_dfl_wq;

static struct delayed_work *queued[8];
static void (*remove_action)(void *);
static void *remove_data;
static bool fail_cvp_create, fail_mvm_start;
static int alive;

void fake_log(const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	if (fmt[strlen(fmt) - 1] != '\n')
		putchar('\n');
}

void *devm_kzalloc(struct device *dev, size_t size, int gfp)
{
	(void)dev;
	(void)gfp;
	return calloc(1, size);
}

int devm_add_action(struct device *dev, void (*action)(void *), void *data)
{
	(void)dev;
	remove_action = action;
	remove_data = data;
	return 0;
}

void mutex_init(struct mutex *m)
{
	m->held = false;
}

void mutex_lock(struct mutex *m)
{
	if (m->held) {
		fprintf(stderr, "deadlock: a held mutex locked again\n");
		exit(2);
	}
	m->held = true;
}

void mutex_unlock(struct mutex *m)
{
	m->held = false;
}

void mutex_destroy(struct mutex *m)
{
	(void)m;
}

unsigned long msecs_to_jiffies(unsigned int ms)
{
	return ms;
}

bool mod_delayed_work(struct workqueue_struct *wq, struct delayed_work *dw,
		      unsigned long delay)
{
	size_t i;

	if (wq != system_dfl_wq) {
		fprintf(stderr, "work queued on another workqueue\n");
		exit(2);
	}
	fake_log("queue reroute in %lu ms", delay);
	if (dw->pending)
		return true;
	for (i = 0; i < sizeof(queued) / sizeof(queued[0]); i++) {
		if (!queued[i]) {
			queued[i] = dw;
			dw->pending = true;
			return false;
		}
	}
	fprintf(stderr, "too much work queued\n");
	exit(2);
}

bool cancel_delayed_work_sync(struct delayed_work *dw)
{
	size_t i;

	for (i = 0; i < sizeof(queued) / sizeof(queued[0]); i++) {
		if (queued[i] == dw) {
			queued[i] = NULL;
			dw->pending = false;
			fake_log("cancel reroute");
			return true;
		}
	}
	return false;
}

static void run_work(void)
{
	size_t i;

	for (i = 0; i < sizeof(queued) / sizeof(queued[0]); i++) {
		struct delayed_work *dw = queued[i];

		if (!dw)
			continue;
		queued[i] = NULL;
		dw->pending = false;
		fake_log("run reroute");
		dw->work.func(&dw->work);
	}
}

static const char *service(const struct q6voice_session *s)
{
	return s->type == Q6VOICE_SERVICE_MVM ? "mvm" : "cvp";
}

static struct q6voice_session *session(enum q6voice_service_type type)
{
	struct q6voice_session *s = calloc(1, sizeof(*s));

	s->type = type;
	alive++;
	return s;
}

void q6voice_session_release(struct q6voice_session *s)
{
	fake_log("%s release", service(s));
	alive--;
	free(s);
}

int q6afe_get_port_id(int index)
{
	switch (index) {
	case SLIMBUS_0_RX:
		return 0x4000;
	case SLIMBUS_0_TX:
		return 0x4001;
	case QUATERNARY_MI2S_RX:
		return 0x1006;
	}
	return 0xffff;
}

struct q6voice_session *q6mvm_session_create(enum q6voice_path_type path)
{
	fake_log("mvm create path %d", path);
	return session(Q6VOICE_SERVICE_MVM);
}

int q6mvm_attach(struct q6voice_session *mvm, struct q6voice_session *cvp,
		 bool state)
{
	fake_log("mvm %s %s", state ? "attach" : "detach", service(cvp));
	(void)mvm;
	return 0;
}

int q6mvm_start(struct q6voice_session *mvm, bool state)
{
	(void)mvm;
	if (state && fail_mvm_start) {
		fake_log("mvm start: timed out");
		return -ETIMEDOUT;
	}
	fake_log("mvm %s", state ? "start" : "stop");
	return 0;
}

struct q6voice_session *q6cvp_session_create(enum q6voice_path_type path,
					     u16 tx_port, u16 rx_port,
					     u32 tx_topo, u32 rx_topo)
{
	(void)tx_topo;
	(void)rx_topo;
	if (fail_cvp_create) {
		fake_log("cvp create path %d tx 0x%x rx 0x%x: timed out", path, tx_port, rx_port);
		return ERR_PTR(-ETIMEDOUT);
	}
	fake_log("cvp create path %d tx 0x%x rx 0x%x", path, tx_port, rx_port);
	return session(Q6VOICE_SERVICE_CVP);
}

struct q6voice_session *q6cvp_session_create_v3(enum q6voice_path_type path,
						u16 tx_port, u16 rx_port,
						u32 tx_topo, u32 rx_topo)
{
	return q6cvp_session_create(path, tx_port, rx_port, tx_topo, rx_topo);
}

int q6cvp_send_channel_info(struct q6voice_session *cvp, bool is_tx)
{
	(void)cvp;
	(void)is_tx;
	return 0;
}

int q6cvp_send_media_format(struct q6voice_session *cvp, int port_id, bool is_tx)
{
	(void)cvp;
	(void)port_id;
	(void)is_tx;
	return 0;
}

int q6cvp_topology_commit(struct q6voice_session *cvp)
{
	(void)cvp;
	return 0;
}

int q6cvp_enable(struct q6voice_session *cvp, bool state)
{
	fake_log("cvp %s", state ? "enable" : "disable");
	(void)cvp;
	return 0;
}

static void step(const char *name)
{
	printf("== %s\n", name);
}

static void open_pcm(struct q6voice *v)
{
	int ret = q6voice_start(v, PATH, true);

	if (!ret)
		ret = q6voice_start(v, PATH, false);
	if (ret)
		fake_log("q6voice_start: %d", ret);
}

static void close_pcm(struct q6voice *v)
{
	q6voice_stop(v, PATH, true);
	q6voice_stop(v, PATH, false);
}

int main(void)
{
	static struct device dev;
	struct q6voice *v = q6voice_create(&dev, false);

	if (IS_ERR(v))
		return 1;

	step("call on the earpiece");
	/* The verb's (HiFi's, then Voice Call's) routes; q6voiced opens. */
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	q6voice_set_port(v, PATH, true, SLIMBUS_0_TX);
	open_pcm(v);
	run_work();

	step("speaker");
	q6voice_set_port(v, PATH, false, QUATERNARY_MI2S_RX);
	run_work();

	step("a run of alsaucm sets the verb's port, then the speaker's again");
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	q6voice_set_port(v, PATH, false, QUATERNARY_MI2S_RX);
	run_work();

	step("earpiece again");
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	run_work();

	step("the port cleared");
	q6voice_set_port(v, PATH, false, 0);
	run_work();
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	run_work();

	step("hang up");
	q6voice_set_port(v, PATH, false, QUATERNARY_MI2S_RX);
	close_pcm(v);
	run_work();

	step("a port set without a call");
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	run_work();

	step("a call on the speaker from the start");
	q6voice_set_port(v, PATH, false, QUATERNARY_MI2S_RX);
	open_pcm(v);
	run_work();
	close_pcm(v);

	step("a restart that fails, then hang up");
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	open_pcm(v);
	fail_cvp_create = true;
	q6voice_set_port(v, PATH, false, QUATERNARY_MI2S_RX);
	run_work();
	fail_cvp_create = false;
	close_pcm(v);

	step("a restart that fails, then another port");
	open_pcm(v);
	fail_cvp_create = true;
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	run_work();
	fail_cvp_create = false;
	q6voice_set_port(v, PATH, false, QUATERNARY_MI2S_RX);
	run_work();
	close_pcm(v);

	step("a restart that fails once its session is created, then the same port");
	open_pcm(v);
	fail_mvm_start = true;
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	run_work();
	fail_mvm_start = false;
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	run_work();
	close_pcm(v);

	step("removed during a call");
	open_pcm(v);
	q6voice_set_port(v, PATH, false, SLIMBUS_0_RX);
	remove_action(remove_data);
	run_work();

	step("end");
	printf("sessions alive: %d\n", alive);
	return 0;
}
