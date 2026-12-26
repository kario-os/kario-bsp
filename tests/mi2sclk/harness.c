/*
 * Opens and closes a Qualcomm sound card's back ends as the ASoC core does
 * (mi2s-clk-test.py), with a machine driver's startup and shutdown as the
 * back ends' link ops: sdm845.c's (the OnePlus 6T) or, with -DSM8250,
 * sm8250.c's (the QCM6490 phones), the file MACHINE_C names. The ADSP is
 * a table of its LPASS clocks: q6afe sends each set_sysclk of a CPU DAI as
 * one AFE_PARAM_ID_CLOCK_SET, enabled at its frequency or disabled at 0,
 * and the last one for a clock stands.
 *
 * The core (sound/soc/soc-pcm.c, soc-link.c): a back end starts when the
 * first front end on it does and stops when the last one does
 * (dpcm_be_dai_startup(), dpcm_be_dai_shutdown()); it starts with the
 * link's startup, then the DAIs'; a DAI that refuses rolls back with the
 * DAIs' shutdowns, then the link's, which runs only after a link startup
 * that succeeded (soc_pcm_clean(), snd_soc_link_shutdown()).
 *
 * Steps, one per argument:
 *   open:PORT     a front end starts on the port's back end
 *   refused:PORT  one does, and the codec's DAI refuses to start (report
 *                 019's TFA9894 without its container file)
 *   close:PORT    a front end on it stops
 * Each step prints "== step", the ADSP's clock commands ("afe CLOCK
 * FREQ"), what the driver logged, and "on" with the clocks left enabled.
 */
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include "fake-kernel.h"

#include MACHINE_C

#ifdef SM8250
#define MACHINE_DATA		sm8250_snd_data
#define MACHINE_STARTUP		sm8250_snd_startup
#define MACHINE_SHUTDOWN	sm8250_snd_shutdown
#else
#define MACHINE_DATA		sdm845_snd_data
#define MACHINE_STARTUP		sdm845_snd_startup
#define MACHINE_SHUTDOWN	sdm845_snd_shutdown
#endif

#define EINVAL	22

static const struct {
	int id;
	const char *name;
} clocks[] = {
	{ Q6AFE_LPASS_CLK_ID_PRI_MI2S_IBIT, "PRI_MI2S_IBIT" },
	{ Q6AFE_LPASS_CLK_ID_SEC_MI2S_IBIT, "SEC_MI2S_IBIT" },
	{ Q6AFE_LPASS_CLK_ID_TER_MI2S_IBIT, "TER_MI2S_IBIT" },
	{ Q6AFE_LPASS_CLK_ID_QUAD_MI2S_IBIT, "QUAD_MI2S_IBIT" },
	{ Q6AFE_LPASS_CLK_ID_QUAD_TDM_IBIT, "QUAD_TDM_IBIT" },
	{ Q6AFE_LPASS_CLK_ID_MCLK_1, "MCLK_1" },
};
#define NCLOCKS	(sizeof(clocks) / sizeof(clocks[0]))
static unsigned int adsp[NCLOCKS];

struct be {
	int id;
	const char *name;
	int users;
	bool marked;
	struct snd_soc_dai cpu, codec;
	struct snd_soc_dai *codecs[1];
	struct snd_soc_component component;
	struct snd_soc_pcm_runtime rtd;
	struct snd_pcm_substream substream;
};

static struct be bes[] = {
	{ .id = PRIMARY_MI2S_RX, .name = "PRIMARY_MI2S_RX" },
	{ .id = PRIMARY_MI2S_TX, .name = "PRIMARY_MI2S_TX" },
	{ .id = SECONDARY_MI2S_RX, .name = "SECONDARY_MI2S_RX" },
	{ .id = SECONDARY_MI2S_TX, .name = "SECONDARY_MI2S_TX" },
	{ .id = TERTIARY_MI2S_RX, .name = "TERTIARY_MI2S_RX" },
	{ .id = QUATERNARY_MI2S_RX, .name = "QUATERNARY_MI2S_RX" },
	{ .id = QUATERNARY_TDM_RX_0, .name = "QUATERNARY_TDM_RX_0" },
	{ .id = QUATERNARY_TDM_TX_0, .name = "QUATERNARY_TDM_TX_0" },
	{ .id = SLIMBUS_0_RX, .name = "SLIMBUS_0_RX" },
	{ .id = RX_CODEC_DMA_RX_0, .name = "RX_CODEC_DMA_RX_0" },
};
#define NBES	(sizeof(bes) / sizeof(bes[0]))

static struct MACHINE_DATA data;
static struct snd_soc_card card = { .drvdata = &data };
static struct device dev = { .name = "sound" };

void fake_log(const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	vprintf(fmt, ap);
	va_end(ap);
	if (fmt[strlen(fmt) - 1] != '\n')
		putchar('\n');
}

int snd_soc_dai_set_sysclk(struct snd_soc_dai *dai, int clk_id, unsigned int freq, int dir)
{
	size_t i;

	(void)dir;
	if (!dai->cpu)
		return 0;
	for (i = 0; i < NCLOCKS; i++) {
		if (clocks[i].id == clk_id) {
			printf("afe %s %u\n", clocks[i].name, freq);
			adsp[i] = freq;
			return 0;
		}
	}
	printf("error: no clock 0x%x in the harness\n", clk_id);
	return -EINVAL;
}

int snd_soc_dai_set_fmt(struct snd_soc_dai *dai, unsigned int fmt)
{
	(void)dai;
	(void)fmt;
	return 0;
}

int snd_soc_component_set_sysclk(struct snd_soc_component *component, int clk_id, int source,
				 unsigned int freq, int dir)
{
	(void)component;
	(void)clk_id;
	(void)source;
	(void)freq;
	(void)dir;
	return 0;
}

int qcom_snd_sdw_startup(struct snd_pcm_substream *substream)
{
	(void)substream;
	return 0;
}

void qcom_snd_sdw_shutdown(struct snd_pcm_substream *substream)
{
	(void)substream;
}

struct sdw_stream_runtime *qcom_snd_sdw_get_stream(struct snd_pcm_substream *substream)
{
	(void)substream;
	return NULL;
}

void sdw_release_stream(struct sdw_stream_runtime *stream)
{
	(void)stream;
}

/* snd_soc_link_shutdown(): a rollback only undoes a link startup that succeeded. */
static void link_shutdown(struct be *be, bool rollback)
{
	if (rollback && !be->marked)
		return;
	MACHINE_SHUTDOWN(&be->substream);
	be->marked = false;
}

/* __soc_pcm_open() of a back end: the link's startup, then the DAIs'. */
static int be_open(struct be *be, bool refuse)
{
	int ret = MACHINE_STARTUP(&be->substream);

	if (ret < 0)
		return ret;
	be->marked = true;
	if (refuse) {
		printf("error: %s: the codec's DAI refused to start\n", be->name);
		link_shutdown(be, true);
		return -EINVAL;
	}
	return 0;
}

static struct be *port(const char *name)
{
	size_t i;

	for (i = 0; i < NBES; i++)
		if (!strcmp(bes[i].name, name))
			return &bes[i];
	fprintf(stderr, "no port %s\n", name);
	exit(2);
}

int main(int argc, char **argv)
{
	size_t i;
	int a;

	for (i = 0; i < NBES; i++) {
		struct be *be = &bes[i];

		be->cpu = (struct snd_soc_dai){ .id = be->id, .cpu = true, .dev = &dev };
		be->component.name_prefix = "Left";
		be->codec = (struct snd_soc_dai){ .dev = &dev, .component = &be->component };
		be->codecs[0] = &be->codec;
		be->rtd = (struct snd_soc_pcm_runtime){ .card = &card, .dev = &dev, .cpu_dai = &be->cpu,
							.codec_dais = be->codecs, .num_codecs = 1 };
		be->substream = (struct snd_pcm_substream){ .rtd = &be->rtd };
	}
	for (a = 1; a < argc; a++) {
		char *step = argv[a], *colon = strchr(step, ':');
		struct be *be;

		if (!colon) {
			fprintf(stderr, "step %s: no port\n", step);
			return 2;
		}
		*colon = '\0';
		be = port(colon + 1);
		printf("== %s %s\n", step, be->name);
		if (!strcmp(step, "open") || !strcmp(step, "refused")) {
			if (be->users++ == 0 && be_open(be, !strcmp(step, "refused")) < 0)
				be->users--;
		} else if (!strcmp(step, "close")) {
			if (be->users == 0)
				printf("error: %s closed with no front end on it\n", be->name);
			else if (--be->users == 0)
				link_shutdown(be, false);
		} else {
			fprintf(stderr, "no step %s\n", step);
			return 2;
		}
		printf("on");
		for (i = 0; i < NCLOCKS; i++)
			if (adsp[i])
				printf(" %s", clocks[i].name);
		putchar('\n');
	}
	return 0;
}
