/* SPDX-License-Identifier: GPL-2.0-or-later */
/*
 * Universal Flash Storage Host controller driver
 * Copyright (C) 2011-2013 Samsung India Software Operations
 * Copyright (c) 2013-2016, The Linux Foundation. All rights reserved.
 *
 * Authors:
 *	Santosh Yaraganavi <santosh.sy@samsung.com>
 *	Vinayak Holikatti <h.vinayak@samsung.com>
 */

/* include/ufs/ufshcd.h at linux-yocto 6.18.54 (8372c22a7d24), lines
 * 948-955 and 1124-1129: the end of struct ufs_hba's kernel-doc and of
 * the struct, where patch 0018 adds its member. Read, not compiled.
 */

 * @pm_qos_mutex: synchronizes PM QoS request and status updates
 * @critical_health_count: count of critical health exceptions
 * @dev_lvl_exception_count: count of device level exceptions since last reset
 * @dev_lvl_exception_id: vendor specific information about the
 * device level exception event.
 */
struct ufs_hba {
	void __iomem *mmio_base;

	int critical_health_count;
	atomic_t dev_lvl_exception_count;
	u64 dev_lvl_exception_id;
};

/**
