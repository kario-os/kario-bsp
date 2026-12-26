// SPDX-License-Identifier: GPL-2.0
// Copyright (c) 2017-2018, The Linux Foundation. All rights reserved.

/* drivers/i2c/busses/i2c-qcom-geni.c at linux-yocto 6.18.54
 * (8372c22a7d24), lines 752-762, 884-898 and 949-954: setup_gpi_dma()
 * asking for the GPI DMA engine's channels, and geni_i2c_probe() taking
 * them for a serial engine without its FIFO and returning their error.
 */

static int setup_gpi_dma(struct geni_i2c_dev *gi2c)
{
	int ret;

	geni_se_select_mode(&gi2c->se, GENI_GPI_DMA);
	gi2c->tx_c = dma_request_chan(gi2c->se.dev, "tx");
	if (IS_ERR(gi2c->tx_c)) {
		ret = dev_err_probe(gi2c->se.dev, PTR_ERR(gi2c->tx_c),
				    "Failed to get tx DMA ch\n");
		goto err_tx;
	}

	if (desc && desc->no_dma_support) {
		fifo_disable = false;
		gi2c->no_dma = true;
	} else {
		fifo_disable = readl_relaxed(gi2c->se.base + GENI_IF_DISABLE_RO) & FIFO_IF_DISABLE;
	}

	if (fifo_disable) {
		/* FIFO is disabled, so we can only use GPI DMA */
		gi2c->gpi_mode = true;
		ret = setup_gpi_dma(gi2c);
		if (ret)
			goto err_resources;

		dev_dbg(dev, "Using GPI DMA mode for I2C\n");

err_resources:
	geni_se_resources_off(&gi2c->se);
err_clk:
	clk_disable_unprepare(gi2c->core_clk);

	return ret;
