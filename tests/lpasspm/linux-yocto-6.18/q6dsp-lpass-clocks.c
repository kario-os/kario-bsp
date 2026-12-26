// SPDX-License-Identifier: GPL-2.0
// Copyright (c) 2020, Linaro Limited

/* sound/soc/qcom/qdsp6/q6dsp-lpass-clocks.c at linux-yocto 6.18.54 (8372c22a7d24),
 * lines 103-106: the ops of q6afe's vote clocks, LPASS_HW_MACRO_VOTE and
 * LPASS_HW_DCODEC_VOTE among them.
 */

static const struct clk_ops clk_vote_q6dsp_ops = {
	.prepare	= clk_vote_q6dsp_block,
	.unprepare	= clk_unvote_q6dsp_block,
};
