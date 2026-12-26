/*
 * What the machine drivers' back end startup and shutdown take from the
 * kernel, for building them as a program (mi2s-clk-test.py): sdm845.c's
 * of the OnePlus 6T's tag and sm8250.c's of linux-yocto 6.18.54. The
 * values are the kernel's (include/dt-bindings/sound/qcom,q6dsp-lpass-
 * ports.h, sound/soc/qcom/qdsp6/q6afe.h, include/sound/soc-dai.h); the
 * calls are harness.c's fakes.
 */
#ifndef FAKE_KERNEL_H
#define FAKE_KERNEL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define SLIMBUS_0_RX		2
#define SLIMBUS_6_TX		15
#define PRIMARY_MI2S_RX		16
#define PRIMARY_MI2S_TX		17
#define SECONDARY_MI2S_RX	18
#define SECONDARY_MI2S_TX	19
#define TERTIARY_MI2S_RX	20
#define TERTIARY_MI2S_TX	21
#define QUATERNARY_MI2S_RX	22
#define QUATERNARY_MI2S_TX	23
#define QUATERNARY_TDM_RX_0	72
#define QUATERNARY_TDM_TX_0	73
#define RX_CODEC_DMA_RX_0	113
/* Room for every port above (the kernel's is LPASS_MAX_PORT + 14). */
#define AFE_PORT_MAX		128

#define Q6AFE_LPASS_CLK_ID_PRI_MI2S_IBIT	0x100
#define Q6AFE_LPASS_CLK_ID_SEC_MI2S_IBIT	0x102
#define Q6AFE_LPASS_CLK_ID_TER_MI2S_IBIT	0x104
#define Q6AFE_LPASS_CLK_ID_QUAD_MI2S_IBIT	0x106
#define Q6AFE_LPASS_CLK_ID_QUAD_TDM_IBIT	0x206
#define Q6AFE_LPASS_CLK_ID_MCLK_1		0x300

#define SNDRV_PCM_STREAM_PLAYBACK	0
#define SNDRV_PCM_STREAM_CAPTURE	1
#define SND_SOC_CLOCK_IN		0
#define SND_SOC_DAIFMT_I2S		1
#define SND_SOC_DAIFMT_DSP_B		5
#define SND_SOC_DAIFMT_NB_NF		(0 << 8)
#define SND_SOC_DAIFMT_IB_NF		(3 << 8)
#define SND_SOC_DAIFMT_BP_FP		(1 << 12)
#define SND_SOC_DAIFMT_BC_FC		(4 << 12)

struct device { const char *name; };
struct snd_soc_jack { int unused; };
struct snd_soc_component { const char *name_prefix; };

struct snd_soc_dai {
	int id;
	bool cpu;
	struct device *dev;
	struct snd_soc_component *component;
};

struct snd_soc_card { void *drvdata; };

struct snd_soc_pcm_runtime {
	struct snd_soc_card *card;
	struct device *dev;
	struct snd_soc_dai *cpu_dai;
	struct snd_soc_dai **codec_dais;
	int num_codecs;
};

struct snd_pcm_substream {
	struct snd_soc_pcm_runtime *rtd;
	int stream;
};

struct sdw_stream_runtime;

static inline struct snd_soc_pcm_runtime *snd_soc_substream_to_rtd(struct snd_pcm_substream *substream)
{
	return substream->rtd;
}

static inline void *snd_soc_card_get_drvdata(struct snd_soc_card *card)
{
	return card->drvdata;
}

static inline struct snd_soc_dai *snd_soc_rtd_to_cpu(struct snd_soc_pcm_runtime *rtd, int n)
{
	(void)n;
	return rtd->cpu_dai;
}

static inline struct snd_soc_dai *snd_soc_rtd_to_codec(struct snd_soc_pcm_runtime *rtd, int n)
{
	return rtd->codec_dais[n];
}

#define for_each_rtd_codec_dais(rtd, i, dai) \
	for ((i) = 0; (i) < (rtd)->num_codecs && ((dai) = (rtd)->codec_dais[i]); (i)++)

/* A CPU DAI's is q6afe-dai's q6afe_mi2s_set_sysclk(): one clock set in the ADSP. */
int snd_soc_dai_set_sysclk(struct snd_soc_dai *dai, int clk_id, unsigned int freq, int dir);
int snd_soc_dai_set_fmt(struct snd_soc_dai *dai, unsigned int fmt);
int snd_soc_component_set_sysclk(struct snd_soc_component *component, int clk_id, int source,
				 unsigned int freq, int dir);

/* sdw.c's: SoundWire streams, none on an MI2S or SLIMbus port. */
int qcom_snd_sdw_startup(struct snd_pcm_substream *substream);
void qcom_snd_sdw_shutdown(struct snd_pcm_substream *substream);
struct sdw_stream_runtime *qcom_snd_sdw_get_stream(struct snd_pcm_substream *substream);
void sdw_release_stream(struct sdw_stream_runtime *stream);

void fake_log(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define dev_err(dev, ...)	((void)(dev), fake_log("error: " __VA_ARGS__))
#define pr_err(...)		fake_log("error: " __VA_ARGS__)

#endif
