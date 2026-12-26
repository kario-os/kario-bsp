// SPDX-License-Identifier: GPL-2.0
/*
 * Runs GLINK's qcom_glink_rx_open() and qcom_glink_rx_data() of linux-yocto
 * 6.18.54 (glink-wake-test.py) on one edge, a remote processor's, with the
 * wakeup core and the sysfs file power/wakeup as drivers/base/power has
 * them. Each step does what the kernel does on that edge and prints, as a
 * line of JSON, what was logged, pm_system_wakeup()'s calls (each one ends
 * s2idle) and each channel's rpmsg device: its name, power/wakeup (null
 * without the file), its wakeup source's counts and the messages its
 * endpoint received.
 *     harness --edge NAME step...
 * open CH RCID        the remote opens CH (GLINK_CMD_OPEN): rx_open() makes
 *                     its rpmsg device, a child of the edge's device NAME
 * fail-open CH RCID   the same, with rpmsg_register_device() failing
 * udev GLOB           phone-qcom-wake's rule: "enabled" into power/wakeup of
 *                     each rpmsg device whose name matches GLOB
 * probe CH            a driver binds CH's device (qrtr on IPCRTR): its
 *                     endpoint, as qcom_glink_create_ept() makes it, and an
 *                     intent advertised for each message
 * suspend             user space wrote /sys/power/wakeup_count and the
 *                     system entered s2idle; GLINK's interrupt, requested
 *                     with IRQF_NO_SUSPEND, still runs the receive path
 * resume              the system resumed
 * data CH LEN N       the remote sends LEN bytes on CH in N packets (one
 *                     TX_DATA, then TX_DATA_CONT), each read by rx_data()
 */
#include <fnmatch.h>
#include <stdarg.h>

#include "fake-kernel.h"

struct qcom_glink;
struct glink_channel;

/* qcom_glink_native.c's own, outside the excerpt. */
#define GLINK_CMD_TX_DATA 9
#define GLINK_CMD_TX_DATA_CONT 12
#define trace_qcom_glink_cmd_tx_data_rx(...) do { } while (0)
#define trace_qcom_glink_cmd_open_rx(...) do { } while (0)

static const struct rpmsg_device_ops glink_device_ops = { NULL };
static struct glink_channel *qcom_glink_alloc_channel(struct qcom_glink *glink, const char *name);
static void qcom_glink_channel_release(struct kref *ref);
static void qcom_glink_rx_peek(struct qcom_glink *glink, void *data, unsigned int offset, size_t count);
static void qcom_glink_rx_advance(struct qcom_glink *glink, size_t count);
static struct device_node *qcom_glink_match_channel(struct device_node *node, const char *channel);
static void qcom_glink_rpdev_release(struct device *dev);

#include GLINK_C

#define MAX_CHANNELS 8
#define MAX_LOG 16

struct chan {
	char name[RPMSG_NAME_SIZE];
	struct glink_channel *channel;
	int msgs;
};

static struct chan chans[MAX_CHANNELS];
static int nchans;
static char logs[MAX_LOG][160];
static int nlogs;
static bool fail_register;
static u32 next_liid = 1;

/* The receive FIFO: what the remote wrote, from rx_head on. */
static u8 fifo[1 << 16];
static size_t rx_head, rx_tail;

void harness_log(const char *fmt, ...)
{
	va_list ap;

	if (nlogs == MAX_LOG)
		return;
	va_start(ap, fmt);
	vsnprintf(logs[nlogs], sizeof(logs[nlogs]), fmt, ap);
	va_end(ap);
	logs[nlogs][strcspn(logs[nlogs], "\n")] = 0;
	nlogs++;
}

static struct glink_channel *qcom_glink_alloc_channel(struct qcom_glink *glink, const char *name)
{
	struct glink_channel *channel = kzalloc(sizeof(*channel), GFP_KERNEL);

	channel->glink = glink;
	channel->name = strdup(name);
	INIT_LIST_HEAD(&channel->done_intents);
	channel->refcount.refcount = 1;
	return channel;
}

static void qcom_glink_channel_release(struct kref *ref)
{
	struct glink_channel *channel = container_of(ref, struct glink_channel, refcount);

	free(channel->name);
	free(channel);
}

static void qcom_glink_rx_peek(struct qcom_glink *glink, void *data, unsigned int offset, size_t count)
{
	memcpy(data, fifo + rx_head + offset, count);
}

static void qcom_glink_rx_advance(struct qcom_glink *glink, size_t count)
{
	rx_head += count;
}

static struct device_node *qcom_glink_match_channel(struct device_node *node, const char *channel)
{
	return NULL;
}

static void qcom_glink_rpdev_release(struct device *dev)
{
	free(to_rpmsg_device(dev));
}

int rpmsg_register_device(struct rpmsg_device *rpdev)
{
	struct device *dev = &rpdev->dev;

	if (fail_register) {
		fail_register = false;
		dev->release(dev);
		return -ENOMEM;
	}
	if (snprintf(dev->name, sizeof(dev->name), "%s.%s.%d.%d", dev->parent->name, rpdev->id.name,
		     (int)rpdev->src, (int)rpdev->dst) >= (int)sizeof(dev->name)) {
		fprintf(stderr, "harness: device name too long\n");
		exit(2);
	}
	dev->registered = true;
	return 0;
}

static int rx_cb(struct rpmsg_device *rpdev, void *data, int len, void *priv, u32 addr)
{
	((struct chan *)priv)->msgs++;
	return 0;
}

static struct chan *chan_named(const char *name)
{
	for (int i = 0; i < nchans; i++)
		if (!strcmp(chans[i].name, name))
			return &chans[i];
	fprintf(stderr, "harness: no channel %s\n", name);
	exit(2);
}

static void remote_open(struct qcom_glink *glink, const char *name, unsigned int rcid)
{
	char buf[RPMSG_NAME_SIZE];
	struct chan *c = &chans[nchans++];
	int ret;

	snprintf(c->name, sizeof(c->name), "%s", name);
	snprintf(buf, sizeof(buf), "%s", name);
	ret = qcom_glink_rx_open(glink, rcid, buf);
	if (ret)
		harness_log("qcom_glink_rx_open returned %d", ret);
	c->channel = idr_find(&glink->rcids, rcid);
}

static void udev(const char *glob)
{
	for (int i = 0; i < nchans; i++) {
		struct glink_channel *channel = chans[i].channel;
		int ret;

		if (!channel || !channel->rpdev || fnmatch(glob, channel->rpdev->dev.name, 0))
			continue;
		ret = wakeup_store(&channel->rpdev->dev, "enabled");
		if (ret)
			harness_log("%s: writing power/wakeup: %s", channel->rpdev->dev.name, strerror(-ret));
	}
}

static void probe(struct chan *c)
{
	struct rpmsg_endpoint *ept = &c->channel->ept;

	ept->rpdev = c->channel->rpdev;
	ept->cb = rx_cb;
	ept->priv = c;
}

static void remote_send(struct qcom_glink *glink, struct chan *c, unsigned int len, unsigned int packets)
{
	struct glink_core_rx_intent *intent = kzalloc(sizeof(*intent), GFP_KERNEL);
	unsigned int left = len;

	intent->data = malloc(len);
	intent->size = len;
	intent->id = idr_alloc(&c->channel->liids, intent, next_liid, next_liid + 1, GFP_KERNEL);
	next_liid++;
	for (unsigned int i = 0; i < packets; i++) {
		unsigned int chunk = i == packets - 1 ? left : len / packets;
		struct {
			struct glink_msg_hdr msg;
			__le32 chunk_size;
			__le32 left_size;
		} __packed hdr = {
			.msg.cmd = cpu_to_le16(i ? GLINK_CMD_TX_DATA_CONT : GLINK_CMD_TX_DATA),
			.msg.param1 = cpu_to_le16(c->channel->rcid),
			.msg.param2 = cpu_to_le32(intent->id),
			.chunk_size = cpu_to_le32(chunk),
			.left_size = cpu_to_le32(left - chunk),
		};
		size_t size = ALIGN(sizeof(hdr) + chunk, 8);
		int ret;

		rx_head = rx_tail = 0;
		memcpy(fifo, &hdr, sizeof(hdr));
		memset(fifo + sizeof(hdr), 'm', size - sizeof(hdr));
		rx_tail = size;
		left -= chunk;
		ret = qcom_glink_rx_data(glink, rx_tail - rx_head);
		if (ret)
			harness_log("qcom_glink_rx_data returned %d", ret);
		if (rx_head != rx_tail)
			harness_log("rx_data left %zu bytes in the FIFO", rx_tail - rx_head);
	}
}

static void json_str(const char *s)
{
	putchar('"');
	for (; *s; s++) {
		if (*s == '"' || *s == '\\')
			putchar('\\');
		putchar(*s);
	}
	putchar('"');
}

static void print_state(const char *step)
{
	printf("{\"step\": ");
	json_str(step);
	printf(", \"wakeups\": %u, \"channels\": {", pm_abort_suspend);
	for (int i = 0; i < nchans; i++) {
		struct glink_channel *channel = chans[i].channel;
		struct rpmsg_device *rpdev = channel ? channel->rpdev : NULL;
		const char *wakeup = rpdev ? wakeup_show(&rpdev->dev) : NULL;
		struct wakeup_source *ws = rpdev ? rpdev->dev.power.wakeup : NULL;

		printf("%s", i ? ", " : "");
		json_str(chans[i].name);
		printf(": {\"device\": ");
		if (rpdev && rpdev->dev.registered)
			json_str(rpdev->dev.name);
		else
			printf("null");
		printf(", \"wakeup\": ");
		if (wakeup)
			json_str(wakeup);
		else
			printf("null");
		printf(", \"events\": %lu, \"wakeup_count\": %lu, \"msgs\": %d}", ws ? ws->event_count : 0,
		       ws ? ws->wakeup_count : 0, chans[i].msgs);
	}
	printf("}, \"log\": [");
	for (int i = 0; i < nlogs; i++) {
		printf("%s", i ? ", " : "");
		json_str(logs[i]);
	}
	printf("]}\n");
	nlogs = 0;
}

static const char *arg(char **argv, int argc, int i)
{
	if (i >= argc) {
		fprintf(stderr, "harness: %s needs more arguments\n", argv[i - 1]);
		exit(2);
	}
	return argv[i];
}

int main(int argc, char **argv)
{
	struct device_node edge_node = { "glink-edge" };
	struct device edge = { .of_node = &edge_node };
	struct qcom_glink glink = { .dev = &edge, .label = "edge" };
	int i = 1;

	if (argc > 2 && !strcmp(argv[1], "--edge")) {
		snprintf(edge.name, sizeof(edge.name), "%s", argv[2]);
		i = 3;
	} else {
		fprintf(stderr, "usage: harness --edge NAME step...\n");
		return 2;
	}
	for (; i < argc; i++) {
		const char *step = argv[i];

		if (!strcmp(step, "open") || !strcmp(step, "fail-open")) {
			const char *name = arg(argv, argc, ++i);

			fail_register = !strcmp(step, "fail-open");
			remote_open(&glink, name, atoi(arg(argv, argc, ++i)));
		} else if (!strcmp(step, "udev")) {
			udev(arg(argv, argc, ++i));
		} else if (!strcmp(step, "probe")) {
			probe(chan_named(arg(argv, argc, ++i)));
		} else if (!strcmp(step, "suspend")) {
			events_check_enabled = true;
		} else if (!strcmp(step, "resume")) {
			events_check_enabled = false;
		} else if (!strcmp(step, "data")) {
			struct chan *c = chan_named(arg(argv, argc, ++i));
			unsigned int len = atoi(arg(argv, argc, ++i));

			remote_send(&glink, c, len, atoi(arg(argv, argc, ++i)));
		} else {
			fprintf(stderr, "harness: unknown step %s\n", step);
			return 2;
		}
		print_state(step);
	}
	return 0;
}
