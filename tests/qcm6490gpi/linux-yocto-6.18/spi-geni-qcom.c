// SPDX-License-Identifier: GPL-2.0
// Copyright (c) 2017-2018, The Linux foundation. All rights reserved.

/* drivers/spi/spi-geni-qcom.c at linux-yocto 6.18.54 (8372c22a7d24),
 * lines 706-736, in spi_geni_init(): a serial engine without its FIFO
 * takes the GPI DMA engine's channels, and the probe returns the
 * deferral while the engine is not registered.
 */

	fifo_disable = readl(se->base + GENI_IF_DISABLE_RO) & FIFO_IF_DISABLE;
	switch (fifo_disable) {
	case 1:
		ret = spi_geni_grab_gpi_chan(mas);
		if (!ret) { /* success case */
			mas->cur_xfer_mode = GENI_GPI_DMA;
			geni_se_select_mode(se, GENI_GPI_DMA);
			dev_dbg(mas->dev, "Using GPI DMA mode for SPI\n");
			break;
		} else if (ret == -EPROBE_DEFER) {
			return ret;
		}
		/*
		 * in case of failure to get gpi dma channel, we can still do the
		 * FIFO mode, so fallthrough
		 */
		dev_warn(mas->dev, "FIFO mode disabled, but couldn't get DMA, fall back to FIFO mode\n");
		fallthrough;

	case 0:
		mas->cur_xfer_mode = GENI_SE_FIFO;
		geni_se_select_mode(se, GENI_SE_FIFO);
		/* setup_fifo_params assumes that these registers start with a zero value */
		writel(0, se->base + SE_SPI_LOOPBACK);
		writel(0, se->base + SE_SPI_DEMUX_SEL);
		writel(0, se->base + SE_SPI_CPHA);
		writel(0, se->base + SE_SPI_CPOL);
		writel(0, se->base + SE_SPI_DEMUX_OUTPUT_INV);
		ret = 0;
		break;
	}
