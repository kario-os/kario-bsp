/*
 * The OnePlus 6T's SLIMbus streams as a program (slim-chan-test.py): the
 * SLIMbus core's messaging and streams, the Qualcomm NGD controller and the
 * WCD934x codec's stream code of the 6T's tag (the excerpts beside this
 * file, with or without the recipe's patches), on fake-kernel.h, with the
 * bus's manager, the ADSP's, as a fake that keeps the channels the NGD's
 * messages connect, define, activate and remove, and acknowledges each
 * message.
 *
 *   harness <step>...
 *
 * Steps, each on one of the codec's DAIs (AIF1_PB, AIF1_CAP, AIF2_PB,
 * AIF2_CAP): route:<dai>:<port> puts a codec port (RX0..RX12, TX0..TX15) on
 * the DAI, as the codec's mixer controls do; open:<dai> is its hw_params
 * (48 kHz, 16 bits), start:, stop:, pause: and release: its trigger, and
 * close: its hw_free. The program first probes the controller ("== probe",
 * then the stream callbacks it set) and gives the codec the machine
 * driver's channel map. Each step prints "== <step>", the messages the
 * manager received ("adsp ..."), what the kernel logged, then the channels
 * the manager has active ("active ..."), the ports connected ("ports
 * <port>:<channel>...") and the runtime PM votes on the controller ("pm N").
 */
#define _GNU_SOURCE
#include <stdarg.h>
#include <stdio.h>

#include "fake-kernel.h"

#include "drivers/slimbus/messaging.c"
#include "drivers/slimbus/stream.c"

struct qcom_slim_ngd_ctrl;
static struct platform_driver qcom_slim_ngd_driver;
static int qcom_slim_ngd_ssr_notify(struct notifier_block *nb, unsigned long action, void *data);
static void slim_pd_status(int state, char *svc_path, void *priv);
static int of_qcom_slim_ngd_register(struct device *parent, struct qcom_slim_ngd_ctrl *ctrl);

#include "drivers/slimbus/qcom-ngd-ctrl.c"
#include "sound/soc/codecs/wcd934x-chs.c"

/* wcd934x.c's struct wcd934x_codec, of the members the excerpt uses. */
struct wcd934x_codec {
	struct device *dev;
	struct regmap *if_regmap;
	struct slim_device *sdev;
	struct wcd934x_slim_ch rx_chs[WCD934X_RX_MAX];
	struct wcd934x_slim_ch tx_chs[WCD934X_TX_MAX];
	struct wcd_slim_codec_dai_data dai[NUM_CODEC_DAIS];
};

#include "sound/soc/codecs/wcd934x-slim.c"

/* sdm845.c's sdm845_dai_init(): the codec's SLIMbus channels. */
static const unsigned int rx_ch[] = {144, 145, 146, 147, 148, 149, 150, 151, 152, 153, 154, 155, 156};
static const unsigned int tx_ch[] = {128, 129, 130, 131, 132, 133, 134, 135, 136, 137, 138, 139, 140, 141, 142, 143};

/* The codec's interface device's logical address: any the manager gives. */
#define CODEC_LADDR	0x0c

static struct qcom_slim_ngd_ctrl *ngd;
static struct device ngd_dev;

void fake_log(const char *fmt, ...)
{
	char buf[256];
	va_list ap;
	size_t n;

	va_start(ap, fmt);
	vsnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	n = strlen(buf);
	while (n && buf[n - 1] == '\n')
		buf[--n] = 0;
	printf("%s\n", buf);
}

char *fake_kasprintf(const char *fmt, ...)
{
	char *s;
	va_list ap;

	va_start(ap, fmt);
	if (vasprintf(&s, fmt, ap) < 0)
		s = NULL;
	va_end(ap);
	return s;
}

int pm_runtime_get_sync(struct device *dev)
{
	dev->pm_usage++;
	return 1;
}

int pm_runtime_put(struct device *dev)
{
	if (--dev->pm_usage < 0)
		fake_log("error: runtime PM put without a get");
	return 0;
}

int pm_runtime_put_autosuspend(struct device *dev)
{
	return pm_runtime_put(dev);
}

int regmap_write(struct regmap *map, unsigned int reg, unsigned int val)
{
	return 0;
}

void __iomem *devm_platform_get_and_ioremap_resource(struct platform_device *pdev, unsigned int index,
						     struct resource **res)
{
	static u32 regs[0x1000];

	return regs;
}

int platform_get_irq(struct platform_device *pdev, unsigned int num)
{
	return 42;
}

int devm_request_irq(struct device *dev, unsigned int irq, irqreturn_t (*handler)(int irq, void *data),
		     unsigned long flags, const char *name, void *data)
{
	return 0;
}

int platform_driver_register(struct platform_driver *drv)
{
	return 0;
}

void *qcom_register_ssr_notifier(const char *name, struct notifier_block *nb)
{
	static int notifier;

	return &notifier;
}

int qcom_unregister_ssr_notifier(void *notify, struct notifier_block *nb)
{
	return 0;
}

struct pdr_handle *pdr_handle_alloc(void (*status)(int state, char *service_path, void *priv), void *priv)
{
	static char pdr;

	return (struct pdr_handle *)&pdr;
}

struct pdr_service *pdr_add_lookup(struct pdr_handle *pdr, const char *service_name, const char *service_path)
{
	static char pds;

	return (struct pdr_service *)&pds;
}

void pdr_handle_release(struct pdr_handle *pdr)
{
}

static int qcom_slim_ngd_ssr_notify(struct notifier_block *nb, unsigned long action, void *data)
{
	return 0;
}

static void slim_pd_status(int state, char *svc_path, void *priv)
{
}

/*
 * The NGD's own device, its probe and the controller's registration, as
 * far as transfers need them: the bus up, the message queue's buffers.
 */
static int of_qcom_slim_ngd_register(struct device *parent, struct qcom_slim_ngd_ctrl *ctrl)
{
	static struct dma_chan tx, rx;

	ngd = ctrl;
	dev_set_drvdata(&ngd_dev, ctrl);
	ctrl->ctrl.dev = &ngd_dev;
	idr_init(&ctrl->ctrl.tid_idr);
	spin_lock_init(&ctrl->ctrl.txn_lock);
	ctrl->ctrl.sched.clk_state = SLIM_CLK_ACTIVE;
	ctrl->tx_base = calloc(QCOM_SLIM_NGD_DESC_NUM, SLIM_MSGQ_BUF_LEN);
	ctrl->tx_phys_base = (dma_addr_t)(uintptr_t)ctrl->tx_base;
	ctrl->dma_tx_channel = &tx;
	ctrl->dma_rx_channel = &rx;
	ctrl->state = QCOM_SLIM_NGD_CTRL_AWAKE;
	return 0;
}

/* The bus's manager. */
static int chan_active[SLIM_DEVICE_MAX_CHANNELS];
static int chan_next[SLIM_DEVICE_MAX_CHANNELS];
static int port_chan[SLIM_DEVICE_MAX_PORTS];
static u8 acks[8];
static int nacks;

static void ack(u8 tid)
{
	if (nacks < (int)sizeof(acks))
		acks[nacks++] = tid;
}

static void print_chans(const char *what, const u8 *p, int n)
{
	int i;

	printf("adsp %s ch", what);
	for (i = 0; i < n; i++)
		printf(" %d", p[i]);
	printf("\n");
}

/* A message from the NGD: header (length, type, code, logical address), payload. */
static void manager_receive(const u8 *buf)
{
	int rl = buf[0] & 0x1f, mt = buf[0] >> 5, mc = buf[1] & 0x7f, dt = buf[1] >> 7, la = buf[2];
	const u8 *p = buf + 3;
	int n = rl - 3, i;
	char what[64];

	if (mt != SLIM_MSG_MT_DEST_REFERRED_USER || dt != SLIM_MSG_DEST_LOGICALADDR || la != SLIM_LA_MGR || n < 2) {
		printf("adsp not for the manager: mt %d mc 0x%02x dt %d la 0x%02x rl %d\n", mt, mc, dt, la, rl);
		return;
	}
	switch (mc) {
	case SLIM_USR_MC_CONNECT_SRC:
	case SLIM_USR_MC_CONNECT_SINK:
		if (n != 4)
			break;
		printf("adsp %s la %02x port %d ch %d\n", mc == SLIM_USR_MC_CONNECT_SRC ? "CONNECT_SRC" : "CONNECT_SINK",
		       p[0], p[1], p[2]);
		port_chan[p[1] % SLIM_DEVICE_MAX_PORTS] = p[2];
		ack(p[3]);
		return;
	case SLIM_USR_MC_DISCONNECT_PORT:
		if (n != 3)
			break;
		printf("adsp DISCONNECT_PORT la %02x port %d\n", p[0], p[1]);
		port_chan[p[1] % SLIM_DEVICE_MAX_PORTS] = 0;
		ack(p[2]);
		return;
	case SLIM_USR_MC_DEF_ACT_CHAN:
		if (n < 6)
			break;
		snprintf(what, sizeof(what), "DEF_ACT_CHAN la %02x", p[0]);
		print_chans(what, p + 5, n - 5);
		for (i = 5; i < n; i++)
			chan_next[p[i]] = 1;
		ack(p[4]);
		return;
	case SLIM_USR_MC_CHAN_CTRL: {
		static const char *const ops[] = {"activate", "suspend", "remove", "op3"};

		if (n < 3)
			break;
		snprintf(what, sizeof(what), "CHAN_CTRL %s la %02x", ops[p[0] >> 6], p[0] & 0x1f);
		print_chans(what, p + 2, n - 2);
		for (i = 2; i < n; i++)
			chan_next[p[i]] = (p[0] >> 6) == 0 ? 1 : (p[0] >> 6) == 2 ? -1 : 0;
		ack(p[1]);
		return;
	}
	case SLIM_USR_MC_RECONFIG_NOW:
		if (n != 2)
			break;
		printf("adsp RECONFIG_NOW la %02x\n", p[1]);
		for (i = 0; i < SLIM_DEVICE_MAX_CHANNELS; i++) {
			if (chan_next[i])
				chan_active[i] = chan_next[i] > 0;
			chan_next[i] = 0;
		}
		ack(p[0]);
		return;
	}
	printf("adsp unknown: mc 0x%02x, %d bytes\n", mc, n);
}

static struct dma_async_tx_descriptor descs[4];
static struct dma_async_tx_descriptor *pending;
static dma_cookie_t cookie;

struct dma_async_tx_descriptor *dmaengine_prep_slave_single(struct dma_chan *chan, dma_addr_t buf, size_t len,
							    int dir, unsigned long flags)
{
	struct dma_async_tx_descriptor *d = &descs[cookie % 4];

	memset(d, 0, sizeof(*d));
	d->buf = buf;
	d->len = len;
	return d;
}

dma_cookie_t dmaengine_submit(struct dma_async_tx_descriptor *desc)
{
	pending = desc;
	return ++cookie;
}

/* The message goes out, the TX DMA completes, the manager's replies come in. */
void dma_async_issue_pending(struct dma_chan *chan)
{
	struct dma_async_tx_descriptor *d = pending;
	int i, n;

	pending = NULL;
	if (chan != ngd->dma_tx_channel || !d)
		return;
	nacks = 0;
	manager_receive((const u8 *)(uintptr_t)d->buf);
	n = nacks;
	d->callback(d->callback_param);
	for (i = 0; i < n; i++) {
		u8 reply[SLIM_MSGQ_BUF_LEN] = {5 | SLIM_MSG_MT_SRC_REFERRED_USER << 5, SLIM_USR_MC_GENERIC_ACK, 0, acks[i], 0};

		qcom_slim_ngd_rx(ngd, reply);
	}
}

static struct wcd934x_codec wcd;
static struct snd_soc_component component = {.drvdata = &wcd};
static struct snd_soc_dai dais[NUM_CODEC_DAIS];
static struct slim_device sdev;
static struct device codec_dev;

static const struct {
	const char *name;
	int id;
	int stream;
} dai_names[] = {
	{"AIF1_PB", AIF1_PB, SNDRV_PCM_STREAM_PLAYBACK},
	{"AIF1_CAP", AIF1_CAP, SNDRV_PCM_STREAM_CAPTURE},
	{"AIF2_PB", AIF2_PB, SNDRV_PCM_STREAM_PLAYBACK},
	{"AIF2_CAP", AIF2_CAP, SNDRV_PCM_STREAM_CAPTURE},
};

static void probe(void)
{
	static struct platform_device pdev;
	int i, ret;

	printf("== probe\n");
	ret = qcom_slim_ngd_ctrl_probe(&pdev);
	if (ret || !ngd) {
		fprintf(stderr, "probe: %d\n", ret);
		exit(2);
	}
	printf("ops%s%s\n", ngd->ctrl.enable_stream ? " enable_stream" : "",
	       ngd->ctrl.disable_stream ? " disable_stream" : "");

	sdev.ctrl = &ngd->ctrl;
	sdev.laddr = CODEC_LADDR;
	INIT_LIST_HEAD(&sdev.stream_list);
	spin_lock_init(&sdev.stream_list_lock);

	wcd.dev = &codec_dev;
	wcd.sdev = &sdev;
	memcpy(wcd.rx_chs, wcd934x_rx_chs, sizeof(wcd934x_rx_chs));
	memcpy(wcd.tx_chs, wcd934x_tx_chs, sizeof(wcd934x_tx_chs));
	for (i = 0; i < NUM_CODEC_DAIS; i++) {
		INIT_LIST_HEAD(&wcd.dai[i].slim_ch_list);
		dais[i].id = i;
		dais[i].component = &component;
	}
	if (wcd934x_set_channel_map(&dais[0], ARRAY_SIZE(tx_ch), tx_ch, ARRAY_SIZE(rx_ch), rx_ch)) {
		fprintf(stderr, "channel map refused\n");
		exit(2);
	}
}

static void summary(void)
{
	int i;

	printf("active");
	for (i = 0; i < SLIM_DEVICE_MAX_CHANNELS; i++)
		if (chan_active[i])
			printf(" %d", i);
	printf("\nports");
	for (i = 0; i < SLIM_DEVICE_MAX_PORTS; i++)
		if (port_chan[i])
			printf(" %d:%d", i, port_chan[i]);
	printf("\npm %d\n", ngd_dev.pm_usage);
}

static void step(const char *arg)
{
	char verb[16], name[16], port[16] = "";
	struct snd_pcm_substream substream;
	struct wcd_slim_codec_dai_data *d;
	unsigned int i;
	int ret, p;

	printf("== %s\n", arg);
	if (sscanf(arg, "%15[a-z]:%15[A-Z0-9_]:%15s", verb, name, port) < 2)
		goto bad;
	for (i = 0; i < ARRAY_SIZE(dai_names); i++)
		if (!strcmp(name, dai_names[i].name))
			break;
	if (i == ARRAY_SIZE(dai_names))
		goto bad;
	d = &wcd.dai[dai_names[i].id];
	substream.stream = dai_names[i].stream;

	if (!strcmp(verb, "route") && sscanf(port, "RX%d", &p) == 1 && p >= 0 && p < WCD934X_RX_MAX) {
		list_add_tail(&wcd.rx_chs[p].list, &d->slim_ch_list);
	} else if (!strcmp(verb, "route") && sscanf(port, "TX%d", &p) == 1 && p >= 0 && p < WCD934X_TX_MAX) {
		list_add_tail(&wcd.tx_chs[p].list, &d->slim_ch_list);
	} else if (!strcmp(verb, "open") && !*port) {
		d->sconfig.bps = 16;
		d->sconfig.rate = 48000;
		ret = wcd934x_slim_set_hw_params(&wcd, d, substream.stream);
		if (ret)
			printf("error: hw_params: %d\n", ret);
	} else if (!strcmp(verb, "start") && !*port) {
		wcd934x_trigger(&substream, SNDRV_PCM_TRIGGER_START, &dais[dai_names[i].id]);
	} else if (!strcmp(verb, "stop") && !*port) {
		wcd934x_trigger(&substream, SNDRV_PCM_TRIGGER_STOP, &dais[dai_names[i].id]);
	} else if (!strcmp(verb, "pause") && !*port) {
		wcd934x_trigger(&substream, SNDRV_PCM_TRIGGER_PAUSE_PUSH, &dais[dai_names[i].id]);
	} else if (!strcmp(verb, "release") && !*port) {
		wcd934x_trigger(&substream, SNDRV_PCM_TRIGGER_PAUSE_RELEASE, &dais[dai_names[i].id]);
	} else if (!strcmp(verb, "close") && !*port) {
		wcd934x_hw_free(&substream, &dais[dai_names[i].id]);
	} else {
		goto bad;
	}
	summary();
	return;
bad:
	fprintf(stderr, "bad step: %s\n", arg);
	exit(2);
}

int main(int argc, char **argv)
{
	int i;

	setvbuf(stdout, NULL, _IOLBF, 0);
	probe();
	summary();
	for (i = 1; i < argc; i++)
		step(argv[i]);
	return 0;
}
